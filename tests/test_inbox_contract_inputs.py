"""Focused pair admission and semantic-diff evidence for the queue contracts.

The positive cases admit and install one pinned candidate twice, once per app
bundle, then run an isolated child per exact composition pin. Every mismatch
case is refused before admission or, for graph-level damage after install,
before any handler dispatch. The parent freezes its oracle literals before
any child runs and derives the baseline/extended diff from child graph
inventories only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import cast

import pytest
from inbox_contract_inputs import (
    BASELINE_FILES,
    BUNDLES,
    CONFIG_NAME,
    EXPECTED_REVISION,
    EXTENDED_FILES,
    EXTRAS,
    ROOTS,
    InboxContractInputError,
    load,
    provision,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import InstalledCandidate, install_candidate

_REPO = Path(__file__).resolve().parents[1]
_PROBE = _REPO / "tests" / "inbox_contract_probe.py"
_DEPENDENCY_WHEELHOUSE = Path(
    os.environ.get(
        "CODOLOGY_INBOX_CONTRACT_DEPENDENCY_WHEELHOUSE",
        str(_REPO / ".tmp" / "dependency-wheelhouse"),
    )
)
_CLEAN_ENV_KEYS = ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV")
WHEEL_DIGEST = "sha256:006235e14a534c52bc8e6c31f5ca815d71e36d7a1b84352cffba7fa7d8670fc7"
LOCK_DIGEST = "sha256:a5711c4ae43c00e5f3548a36c0ab5f0feb3cdfdc5a5b5256f18a41fe4c7be168"
EXPECTED_INVENTORY = (
    ("argon2-cffi", "25.1.0"),
    ("argon2-cffi-bindings", "26.2.0"),
    ("cffi", "2.1.1"),
    ("codology", "0.1.0"),
    ("pycparser", "3.12"),
)
STATUS = ["status", "str", True, False, None]
SUBMITTED = ["submitted_at", "datetime", True, False, "utc"]
REVIEW_NOTE = ["review_note", "str", False, True, None]
HOLD_NOTE = ["hold_note", "str", False, True, None]
PO = "procurement_fixture.purchase_order"
EX = "finance_fixture.expense_request"
SI = "finance_fixture.supplier_invoice"
BR = "library_fixture.book_reservation"
ILL = "library_fixture.interlibrary_loan"
BAR = "library_fixture.book_acquisition_request"
FINANCE_QUEUE = "finance_fixture.review_queue"
FINANCE_VIEW = "finance_fixture.review_queue_view"
LIBRARY_QUEUE = "library_fixture.loan_queue"
LIBRARY_VIEW = "library_fixture.loan_queue_view"

POSITIVE_PINS: tuple[tuple[str, str, str], ...] = (
    ("baseline", "procurement_finance", f"{FINANCE_QUEUE}@1.0.0"),
    ("baseline", "library", f"{LIBRARY_QUEUE}@1.0.0"),
    ("extended", "procurement_finance", f"{FINANCE_QUEUE}@1.1.0"),
    ("extended", "procurement_finance", f"{FINANCE_QUEUE}@2.0.0"),
    ("extended", "library", f"{LIBRARY_QUEUE}@1.1.0"),
    ("extended", "library", f"{LIBRARY_QUEUE}@2.0.0"),
)


@pytest.fixture(scope="session")
def provisioned() -> Iterator[Path]:
    external = os.environ.get("CODOLOGY_INBOX_CONTRACT_INPUTS")
    if external:
        yield Path(external)
        return
    root = _REPO / ".tmp" / f"inbox-contract-inputs-{uuid.uuid4().hex[:10]}"
    try:
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def inputs_root(provisioned: Path) -> Iterator[Path]:
    root = _REPO / ".tmp" / f"inbox-contract-case-{uuid.uuid4().hex[:10]}"
    shutil.copytree(provisioned, root)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def installed(provisioned: Path) -> Iterator[dict[str, InstalledCandidate]]:
    inputs = load(provisioned)
    base = _REPO / ".tmp" / f"inbox-contract-env-{uuid.uuid4().hex[:10]}"
    base.mkdir(parents=True)
    environments: dict[str, InstalledCandidate] = {}
    try:
        for bundle in BUNDLES:
            admitted = admit_candidate(
                inputs.candidate,
                wheelhouse=inputs.wheelhouse,
                destination=base / f"admitted-{bundle}",
                lock_path=provisioned / "uv.lock",
                roots=list(inputs.roots),
                extras=list(inputs.extras),
            )
            environments[bundle] = install_candidate(
                admitted,
                environment=base / f"environment-{bundle}",
                working_directory=inputs.bundles[bundle].app,
            )
        yield environments
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run_probe(
    candidate: InstalledCandidate,
    app: Path,
    bundle: str,
    domain: str,
    composition: str,
) -> tuple[int, dict[str, object]]:
    environment = os.environ.copy()
    for key in _CLEAN_ENV_KEYS:
        environment.pop(key, None)
    environment["PYTHONNOUSERSITE"] = "1"
    completed = subprocess.run(
        [
            str(candidate.python),
            "-I",
            str(_PROBE),
            "--app",
            str(app),
            "--bundle",
            bundle,
            "--domain",
            domain,
            "--composition",
            composition,
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=app,
        env=environment,
    )
    payload = cast(dict[str, object], json.loads(completed.stdout.strip().splitlines()[-1]))
    return completed.returncode, payload


@pytest.fixture(scope="session")
def observations(
    provisioned: Path, installed: dict[str, InstalledCandidate]
) -> dict[tuple[str, str, str], dict[str, object]]:
    inputs = load(provisioned)
    results: dict[tuple[str, str, str], dict[str, object]] = {}
    for bundle, domain, composition in POSITIVE_PINS:
        code, payload = _run_probe(
            installed[bundle], inputs.bundles[bundle].app, bundle, domain, composition
        )
        assert code == 0, payload
        results[(bundle, domain, composition)] = payload
    return results


def _definitions(payload: Mapping[str, object]) -> dict[str, dict[str, object]]:
    return cast(dict[str, dict[str, object]], cast(dict[str, object], payload["definitions"]))


def _edit_config(root: Path, change: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = cast(dict[str, object], json.loads(path.read_text(encoding="utf-8")))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _wheels(document: dict[str, object]) -> list[dict[str, object]]:
    candidate = cast(dict[str, object], document["candidate"])
    return cast(list[dict[str, object]], candidate["wheels"])


def _missing_dependency_wheel(root: Path) -> None:
    (root / "wheelhouse" / "argon2_cffi-25.1.0-py3-none-any.whl").unlink()


def _extra_dependency_wheel(root: Path) -> None:
    shutil.copy2(
        root / "wheelhouse" / "codology-0.1.0-py3-none-any.whl",
        root / "wheelhouse" / "extra-9.9.9-py3-none-any.whl",
    )


def _wrong_root_pin(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[0]["digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _wrong_dependency_pin(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[-1]["digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _changed_wheel_bytes(root: Path) -> None:
    path = root / "wheelhouse" / "codology-0.1.0-py3-none-any.whl"
    path.write_bytes(path.read_bytes() + b"tamper")


def _wrong_revision(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["revision"] = "0" * 40

    _edit_config(root, change)


def _wrong_lock_digest(root: Path) -> None:
    path = root / "uv.lock"
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _changed_baseline_app(root: Path) -> None:
    path = root / "app-baseline" / "examples" / "inbox_contract" / "baseline.py"
    path.write_bytes(path.read_bytes() + b"# drift\n")


def _missing_extended_app(root: Path) -> None:
    (root / "app-extended" / "examples" / "inbox_contract" / "extended.py").unlink()


def _mixed_bundle_stage(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        bundles = cast(dict[str, object], document["bundles"])
        baseline = cast(dict[str, object], bundles["baseline"])
        baseline["directory"] = "app-extended"

    _edit_config(root, change)


def _mixed_file_content(root: Path) -> None:
    extended = (root / "app-extended" / "examples" / "inbox_contract" / "extended.py").read_bytes()
    target = root / "app-baseline" / "examples" / "inbox_contract" / "baseline.py"
    target.write_bytes(extended)


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "wrong_root_wheel_pin": (_wrong_root_pin, "candidate_wheel_digest_mismatch"),
    "wrong_dependency_pin": (_wrong_dependency_pin, "candidate_wheel_digest_mismatch"),
    "missing_dependency_wheel": (_missing_dependency_wheel, "missing_candidate_wheel"),
    "extra_dependency_wheel": (_extra_dependency_wheel, "extra_candidate_wheel"),
    "changed_wheel_bytes": (_changed_wheel_bytes, "candidate_wheel_digest_mismatch"),
    "wrong_revision": (_wrong_revision, "wrong_revision"),
    "wrong_lock_digest": (_wrong_lock_digest, "lock_digest_mismatch"),
    "changed_baseline_app": (_changed_baseline_app, "app_digest_mismatch"),
    "missing_extended_app": (_missing_extended_app, "missing_app_file"),
    "mixed_bundle_stage": (_mixed_bundle_stage, "missing_staged_app"),
    "mixed_file_content": (_mixed_file_content, "app_digest_mismatch"),
}


def test_provisioned_root_builds_are_independent_and_identical(provisioned: Path) -> None:
    observation = cast(
        dict[str, object],
        json.loads((provisioned / "build-observation.json").read_text(encoding="utf-8")),
    )

    assert observation["baseline_revision"] == EXPECTED_REVISION
    digests = [item["digest"] for item in cast(list[dict[str, object]], observation["root_builds"])]
    assert digests == [WHEEL_DIGEST, WHEEL_DIGEST]
    assert observation["root_wheel_digest"] == WHEEL_DIGEST
    assert observation["lock_digest"] == LOCK_DIGEST
    assert [
        item["name"] for item in cast(list[dict[str, object]], observation["dependency_pins"])
    ] == [
        "argon2-cffi",
        "argon2-cffi-bindings",
        "cffi",
        "pycparser",
    ]


def test_trusted_inputs_pin_both_bundles_and_candidate(provisioned: Path) -> None:
    inputs = load(provisioned)

    assert inputs.revision == EXPECTED_REVISION
    assert inputs.extras == EXTRAS
    assert inputs.roots == ROOTS
    assert tuple(path for path, _ in inputs.bundles["baseline"].files) == tuple(
        sorted(BASELINE_FILES)
    )
    assert tuple(path for path, _ in inputs.bundles["extended"].files) == tuple(
        sorted(EXTENDED_FILES)
    )
    assert inputs.bundles["baseline"].files != inputs.bundles["extended"].files
    baseline_digests = dict(inputs.bundles["baseline"].files)
    extended_digests = dict(inputs.bundles["extended"].files)
    for shared in (
        "examples/inbox_contract/__init__.py",
        "examples/inbox_contract/contract.py",
        "examples/inbox_contract/request.py",
    ):
        assert baseline_digests[shared] == extended_digests[shared]
    assert (
        baseline_digests["examples/inbox_contract/baseline.py"]
        != extended_digests["examples/inbox_contract/extended.py"]
    )
    package_pins = [wheel for wheel in inputs.candidate.wheels if wheel.kind == PACKAGE]
    assert len(package_pins) == 1
    assert package_pins[0].digest == WHEEL_DIGEST
    assert len(inputs.candidate.wheels) == 5


def test_provision_refuses_a_different_base_revision() -> None:
    root = _REPO / ".tmp" / f"inbox-contract-refused-{uuid.uuid4().hex[:10]}"
    with pytest.raises(ValueError, match="reviewed revision"):
        provision(root, _REPO, _DEPENDENCY_WHEELHOUSE, revision="0" * 40)
    assert not root.exists()


def test_both_bundles_install_and_admit_exact_graphs(
    provisioned: Path,
    installed: dict[str, InstalledCandidate],
    observations: dict[tuple[str, str, str], dict[str, object]],
) -> None:
    for bundle, candidate in installed.items():
        assert candidate.environment.name == f"environment-{bundle}"
        assert candidate.inventory == EXPECTED_INVENTORY
        assert candidate.module_origin.is_relative_to(candidate.environment)
        assert candidate.environment.is_relative_to(_REPO / ".tmp")

    for (bundle, domain, composition), payload in observations.items():
        assert payload["bundle"] == bundle
        assert payload["domain"] == domain
        assert payload["admitted"] is True
        assert payload["reason"] == "admitted"
        assert payload["installed_from_site_packages"] is True
        assert payload["app_modules_from_stage"] is True
        assert payload["checkout_imports"] == []
        assert payload["inventory"] == [list(item) for item in EXPECTED_INVENTORY]
        assert payload["handler_calls"] == 0
        assert payload["dispatched"] is False
        assert payload["composition"] == composition
        assert payload["links"] == []
        assert payload["retained"] == [
            ["procurement.approve_purchase_order", "1.2.0"],
            ["guide.library_return_loan", "1.0.0"],
        ]

    report_path = os.environ.get("CODOLOGY_INBOX_CONTRACT_REPORT")
    if report_path:
        inputs = load(provisioned)
        report = {
            "revision": EXPECTED_REVISION,
            "root_wheel_digest": WHEEL_DIGEST,
            "lock_digest": LOCK_DIGEST,
            "inventory": [list(item) for item in EXPECTED_INVENTORY],
            "bundles": {
                bundle: {path: digest for path, digest in inputs.bundles[bundle].files}
                for bundle in BUNDLES
            },
            "observations": {
                f"{bundle}:{domain}:{composition}": {
                    "members": payload["members"],
                    "definitions": payload["definitions"],
                    "query_shape": payload["query_shape"],
                    "inventory": payload["inventory"],
                }
                for (bundle, domain, composition), payload in observations.items()
            },
        }
        Path(report_path).write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


def _fields(definitions: Mapping[str, dict[str, object]], key: str) -> list[object]:
    return cast(list[object], definitions[key]["fields"])


def test_semantic_diff_between_bundles_is_exact_and_classified(
    observations: dict[tuple[str, str, str], dict[str, object]],
) -> None:
    baseline_finance = _definitions(
        observations[("baseline", "procurement_finance", f"{FINANCE_QUEUE}@1.0.0")]
    )
    baseline_library = _definitions(observations[("baseline", "library", f"{LIBRARY_QUEUE}@1.0.0")])
    extended_finance = _definitions(
        observations[("extended", "procurement_finance", f"{FINANCE_QUEUE}@2.0.0")]
    )
    extended_library = _definitions(observations[("extended", "library", f"{LIBRARY_QUEUE}@2.0.0")])

    # Additive concrete fields: minor bump, one optional nullable field each.
    assert _fields(baseline_finance, f"{PO}@1.0.0") == [STATUS, SUBMITTED]
    assert f"{PO}@1.0.0" not in extended_finance
    assert _fields(extended_finance, f"{PO}@1.1.0") == [REVIEW_NOTE, STATUS, SUBMITTED]
    assert _fields(baseline_library, f"{BR}@1.0.0") == [STATUS, SUBMITTED]
    assert f"{BR}@1.0.0" not in extended_library
    assert _fields(extended_library, f"{BR}@1.1.0") == [HOLD_NOTE, STATUS, SUBMITTED]

    # Everything else carried over keeps its exact record.
    assert extended_finance[f"{EX}@1.0.0"] == baseline_finance[f"{EX}@1.0.0"]
    assert extended_library[f"{ILL}@1.0.0"] == baseline_library[f"{ILL}@1.0.0"]
    assert extended_finance["queue.reviewable@1.0.0"] == baseline_finance["queue.reviewable@1.0.0"]
    assert extended_library["queue.reviewable@1.0.0"] == baseline_library["queue.reviewable@1.0.0"]
    assert (
        extended_finance["procurement_fixture.shape_only_purchase@1.0.0"]
        == baseline_finance["procurement_fixture.shape_only_purchase@1.0.0"]
    )

    # Breaking members exist only in the extended bundle, conforming.
    assert _fields(extended_finance, f"{SI}@1.0.0") == [STATUS, SUBMITTED]
    assert extended_finance[f"{SI}@1.0.0"]["owner"] == "finance_fixture.invoice_catalog"
    assert _fields(extended_library, f"{BAR}@1.0.0") == [STATUS, SUBMITTED]
    assert extended_library[f"{BAR}@1.0.0"]["owner"] == "library_fixture.acquisition_catalog"
    assert f"{SI}@1.0.0" not in baseline_finance
    assert f"{BAR}@1.0.0" not in baseline_library

    # Compositions: additive @1.1.0 swaps the minor-bumped member; @2.0.0 adds one.
    assert baseline_finance[f"{FINANCE_QUEUE}@1.0.0"]["members"] == [
        f"{EX}@1.0.0",
        f"{PO}@1.0.0",
    ]
    assert extended_finance[f"{FINANCE_QUEUE}@1.1.0"]["members"] == [
        f"{EX}@1.0.0",
        f"{PO}@1.1.0",
    ]
    assert extended_finance[f"{FINANCE_QUEUE}@2.0.0"]["members"] == [
        f"{EX}@1.0.0",
        f"{SI}@1.0.0",
        f"{PO}@1.1.0",
    ]
    assert baseline_library[f"{LIBRARY_QUEUE}@1.0.0"]["members"] == [
        f"{BR}@1.0.0",
        f"{ILL}@1.0.0",
    ]
    assert extended_library[f"{LIBRARY_QUEUE}@1.1.0"]["members"] == [
        f"{BR}@1.1.0",
        f"{ILL}@1.0.0",
    ]
    assert extended_library[f"{LIBRARY_QUEUE}@2.0.0"]["members"] == [
        f"{BAR}@1.0.0",
        f"{BR}@1.1.0",
        f"{ILL}@1.0.0",
    ]

    # Functions: one view per contract, dependency pinned to that contract.
    for version, dependency in (
        ("1.1.0", f"{FINANCE_QUEUE}@1.1.0"),
        ("2.0.0", f"{FINANCE_QUEUE}@2.0.0"),
    ):
        view = extended_finance[f"{FINANCE_VIEW}@{version}"]
        assert view["dependency"] == dependency
        assert view["permission"] == f"{FINANCE_VIEW}.invoke"
        assert view["fields"] == []
    assert baseline_finance[f"{FINANCE_VIEW}@1.0.0"]["dependency"] == f"{FINANCE_QUEUE}@1.0.0"

    # The shared query shape is identical everywhere and excludes new fields.
    shapes = {
        json.dumps(payload["query_shape"], sort_keys=True) for payload in observations.values()
    }
    assert len(shapes) == 1
    shape = cast(dict[str, object], next(iter(observations.values()))["query_shape"])
    assert shape["projection"] == ["status", "submitted_at"]
    assert shape["predicate_field"] == "status"
    assert shape["order_field"] == "submitted_at"
    for value in shape.values():
        assert "review_note" not in str(value)
        assert "hold_note" not in str(value)

    # Physical bindings: carried members unchanged, extensions exact.
    from examples.inbox_contract import contract as contract_module
    from examples.inbox_contract import request as request_module

    bindings = contract_module.BINDINGS
    assert (
        bindings["extended"]["procurement_finance"]["standard"][EX]
        == bindings["baseline"]["procurement_finance"]["standard"][EX]
    )
    assert (
        bindings["extended"]["procurement_finance"]["field_remap"][EX]
        == bindings["baseline"]["procurement_finance"]["field_remap"][EX]
    )
    extended_bindings = bindings["extended"]
    po_standard = extended_bindings["procurement_finance"]["standard"][PO]
    assert po_standard["table"] == "fixture_purchase_order"
    assert po_standard["extra"] == {"review_note": "review_note"}
    po_remap = extended_bindings["procurement_finance"]["field_remap"][PO]
    assert po_remap["extra"] == {"review_note": "po_review_note"}
    br_standard = extended_bindings["library"]["standard"][BR]
    assert br_standard["extra"] == {"hold_note": "hold_note"}
    br_remap = extended_bindings["library"]["field_remap"][BR]
    assert br_remap["extra"] == {"hold_note": "res_hold_note"}
    si_standard = extended_bindings["procurement_finance"]["standard"][SI]
    assert si_standard["table"] == "fixture_supplier_invoice"
    si_remap = extended_bindings["procurement_finance"]["field_remap"][SI]
    assert si_remap["table"] == "supplier_invoice_v2"
    bar_standard = extended_bindings["library"]["standard"][BAR]
    assert bar_standard["table"] == "fixture_book_acquisition_request"
    bar_remap = extended_bindings["library"]["field_remap"][BAR]
    assert bar_remap["table"] == "acquisition_record_v2"
    assert SI not in bindings["baseline"]["procurement_finance"]["standard"]
    assert BAR not in bindings["baseline"]["library"]["standard"]
    assert request_module.queue_request().count_requested is True
    assert contract_module.QUERY_SHAPE["count_requested"] is True

    # Retained identities outside this load set keep their exact versions.
    from examples.governed_read.model import RETURN
    from examples.procurement_finance.approval_runtime import APPROVE_KEY

    assert (APPROVE_KEY.identity, APPROVE_KEY.version) == (
        "procurement.approve_purchase_order",
        "1.2.0",
    )
    assert (RETURN.identity, RETURN.version) == ("guide.library_return_loan", "1.0.0")


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_bad_input_is_refused_before_lane_opens(inputs_root: Path, damage: str) -> None:
    break_input, reason = _DAMAGES[damage]
    break_input(inputs_root)

    with pytest.raises(InboxContractInputError) as caught:
        load(inputs_root)

    assert caught.value.reason == reason
    assert not (inputs_root / "admitted-baseline").exists()
    assert not (inputs_root / "environment-baseline").exists()
    assert not (inputs_root / "environment-extended").exists()


def test_extended_graph_refuses_a_baseline_pin(
    provisioned: Path, installed: dict[str, InstalledCandidate]
) -> None:
    inputs = load(provisioned)
    code, payload = _run_probe(
        installed["extended"],
        inputs.bundles["extended"].app,
        "extended",
        "procurement_finance",
        f"{FINANCE_QUEUE}@1.0.0",
    )

    assert code == 2
    assert payload["admitted"] is False
    assert payload["reason"] == "composition_pin_unknown"
    assert payload["handler_calls"] == 0
    assert payload["dispatched"] is False


def test_baseline_graph_refuses_a_breaking_pin(
    provisioned: Path, installed: dict[str, InstalledCandidate]
) -> None:
    inputs = load(provisioned)
    code, payload = _run_probe(
        installed["baseline"],
        inputs.bundles["baseline"].app,
        "baseline",
        "library",
        f"{LIBRARY_QUEUE}@2.0.0",
    )

    assert code == 2
    assert payload["admitted"] is False
    assert payload["reason"] == "composition_pin_unknown"
    assert payload["handler_calls"] == 0
    assert payload["dispatched"] is False


def test_mixed_environment_and_bundle_are_refused(
    provisioned: Path, installed: dict[str, InstalledCandidate]
) -> None:
    inputs = load(provisioned)
    cases = (
        ("baseline", "extended"),
        ("extended", "baseline"),
    )
    for env_bundle, app_bundle in cases:
        code, payload = _run_probe(
            installed[env_bundle],
            inputs.bundles[app_bundle].app,
            env_bundle,
            "procurement_finance",
            f"{FINANCE_QUEUE}@1.0.0",
        )
        assert code == 2
        assert payload["admitted"] is False
        assert payload["reason"] == "bundle_module_missing"
        assert payload["handler_calls"] == 0
        assert payload["dispatched"] is False
        assert payload["installed_from_site_packages"] is True


def test_tampered_membership_is_refused_before_dispatch(
    provisioned: Path, installed: dict[str, InstalledCandidate]
) -> None:
    inputs = load(provisioned)
    stage = _REPO / ".tmp" / f"inbox-contract-tamper-{uuid.uuid4().hex[:10]}"
    shutil.copytree(inputs.bundles["extended"].app, stage)
    try:
        target = stage / "examples" / "inbox_contract" / "extended.py"
        text = target.read_text(encoding="utf-8")
        damaged = text.replace(
            "members = (PurchaseOrder, ExpenseRequest, SupplierInvoice)",
            "members = (PurchaseOrder, ExpenseRequest)",
        )
        assert damaged != text
        target.write_text(damaged, encoding="utf-8")
        code, payload = _run_probe(
            installed["extended"],
            stage,
            "extended",
            "procurement_finance",
            f"{FINANCE_QUEUE}@2.0.0",
        )
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    assert code == 2
    assert payload["admitted"] is False
    assert payload["reason"] == "graph_membership_mismatch"
    assert f"{FINANCE_QUEUE}@2.0.0" in cast(list[object], payload["differs"])
    assert payload["handler_calls"] == 0
    assert payload["dispatched"] is False
