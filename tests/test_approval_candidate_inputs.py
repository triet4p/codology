"""Narrow input and install evidence for one locked approval candidate.

The fixture is small and disposable: two local wheels, four pinned graph files
and one host config joining the operation source pin with the candidate pins.
Every rejection is checked before any admission, installation or host startup.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest
from approval_candidate_inputs import (
    CONFIG_NAME,
    ApprovalCandidateInputError,
    load,
    provision,
)

from codology.artifacts.candidate import PACKAGE, admit_candidate
from codology.artifacts.candidate_install import install_candidate

_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def candidate_root() -> Iterator[Path]:
    root = _REPO / ".tmp" / f"approval-candidate-inputs-{uuid.uuid4().hex[:10]}"
    try:
        provision(root)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _edit_config(root: Path, change: Callable[[dict[str, object]], None]) -> None:
    path = root / CONFIG_NAME
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _wheels(document: dict[str, object]) -> list[dict[str, object]]:
    candidate = cast(dict[str, object], document["candidate"])
    return cast(list[dict[str, object]], candidate["wheels"])


def _source(document: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, object], document["operation_source"])


def _missing_app(root: Path) -> None:
    (root / "graph" / "budget.py").unlink()


def _wrong_app(root: Path) -> None:
    path = root / "graph" / "order.py"
    path.write_bytes(path.read_bytes() + b"changed\n")


def _missing_wheel_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[0].pop("digest")

    _edit_config(root, change)


def _wrong_wheel_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _wheels(document)[1]["digest"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _missing_wheel_file(root: Path) -> None:
    (root / "wheelhouse" / "approval_fixture_dep-1.2.3-py3-none-any.whl").unlink()


def _missing_operation_pin(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        _source(document).pop("pin_reference")

    _edit_config(root, change)


def _wrong_operation_hash(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        artifact = cast(dict[str, object], _source(document)["artifact"])
        artifact["sha256"] = "sha256:" + "0" * 64

    _edit_config(root, change)


def _candidate_pair(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["candidates"] = [{"version": "1"}, {"version": "2"}]

    _edit_config(root, change)


def _wrong_extras(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        document["extras"] = ["host", "postgres"]

    _edit_config(root, change)


def _wrong_graph_version(root: Path) -> None:
    def change(document: dict[str, object]) -> None:
        graph = cast(dict[str, object], document["graph"])
        graph["version"] = "2"

    _edit_config(root, change)


_DAMAGES: dict[str, tuple[Callable[[Path], None], str]] = {
    "missing_app": (_missing_app, "missing_app_file"),
    "wrong_app": (_wrong_app, "app_digest_mismatch"),
    "missing_wheel_hash": (_missing_wheel_hash, "invalid_candidate_pin"),
    "wrong_wheel_hash": (_wrong_wheel_hash, "candidate_wheel_digest_mismatch"),
    "missing_wheel_file": (_missing_wheel_file, "missing_candidate_wheel"),
    "missing_operation_pin": (_missing_operation_pin, "missing_operation_pin"),
    "wrong_operation_hash": (_wrong_operation_hash, "operation_artifact_digest_mismatch"),
    "candidate_pair": (_candidate_pair, "multiple_candidates"),
    "wrong_extras": (_wrong_extras, "wrong_extras"),
    "wrong_graph_version": (_wrong_graph_version, "graph_operation_mismatch"),
}


def test_host_config_joins_operation_source_and_candidate_trust(
    candidate_root: Path,
) -> None:
    inputs = load(candidate_root)

    assert inputs.operation.kind == "Action"
    assert inputs.operation.version == "1"
    assert inputs.extras == ("host",)
    assert inputs.pin_reference == "approval-action-pin"
    assert inputs.verified_pin.artifact_digest == next(
        digest for name, digest in inputs.graph_files if name == "graph/approve.py"
    )
    assert len(inputs.graph_files) == 4
    assert inputs.roots == ("approval-fixture-dep",)
    assert inputs.wheelhouse.is_relative_to(candidate_root)
    assert len([wheel for wheel in inputs.candidate.wheels if wheel.kind == PACKAGE]) == 1


def test_validated_inputs_admit_and_install_offline(candidate_root: Path) -> None:
    inputs = load(candidate_root)
    consumer = candidate_root / "consumer"
    consumer.mkdir()

    admitted = admit_candidate(
        inputs.candidate,
        wheelhouse=inputs.wheelhouse,
        destination=candidate_root / "admitted",
        lock_path=candidate_root / "uv.lock",
        roots=list(inputs.roots),
        extras=list(inputs.extras),
    )
    installed = install_candidate(
        admitted,
        environment=candidate_root / "environment",
        working_directory=consumer,
    )

    expected = sorted((("codology", "0.1.0"), ("approval-fixture-dep", "1.2.3")))
    assert installed.inventory == tuple(expected)
    assert installed.module_origin.is_relative_to(installed.environment)


@pytest.mark.parametrize("damage", sorted(_DAMAGES))
def test_bad_input_is_refused_before_host_startup(candidate_root: Path, damage: str) -> None:
    break_input, reason = _DAMAGES[damage]
    break_input(candidate_root)

    with pytest.raises(ApprovalCandidateInputError) as caught:
        load(candidate_root)

    assert caught.value.reason == reason
    assert not (candidate_root / "admitted").exists()
    assert not (candidate_root / "environment").exists()
