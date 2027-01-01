"""Focused checks for the layered check matrix and its separation guarantees."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from codology import check_portable_payload
from conformance.layer_matrix import CellStatus, Layer, load_config, run_matrix
from conformance.layer_matrix.layers import Observation, probe_host
from conformance.layer_matrix.model import Vector


def _cli_observation(config: Any, vector: Vector) -> Observation:
    """Fast in-process equivalent of the CLI probe for runner-level assertions."""
    for key in ("ir", "payload"):
        if not vector.path(config.root, key).is_file():
            return Observation(CellStatus.NOT_EVALUATED, "not_evaluated", f"missing {key}", None)
    result = check_portable_payload(
        vector.path(config.root, "ir").read_bytes(),
        vector.path(config.root, "payload").read_bytes(),
        definition=vector.definition,
    )
    diagnostic = (
        cast(dict[str, Any], json.loads(result.diagnostic.to_json())) if result.diagnostic else {}
    )
    detail = f"{diagnostic['code']}@{diagnostic.get('path') or ''}" if diagnostic else "matched"
    return Observation(
        CellStatus.PASS,
        result.status,
        detail,
        "pass",
    )


def _selected(config: Any, *ids: str) -> tuple[Vector, ...]:
    return tuple(item for item in config.vectors if item.id in ids)


def test_ce1_schema_pass_and_portable_reject_are_both_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config()
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(
        config, workspace=tmp_path, vectors=_selected(config, "M05-ce1-int64-overflow")
    )
    cells = {cell.layer: cell for cell in outcome.cells if cell.vector == "M05-ce1-int64-overflow"}

    assert cells[Layer.SCHEMA].status is CellStatus.PASS
    assert cells[Layer.SCHEMA].result == "pass"
    assert cells[Layer.CLI].status is CellStatus.PASS
    assert cells[Layer.CLI].result == "payload_invalid"
    assert cells[Layer.BINARY].status is CellStatus.PASS
    assert cells[Layer.BINARY].result == "payload_invalid"
    assert cells[Layer.SDK].status is CellStatus.PASS
    assert cells[Layer.SDK].result == "reject"
    assert outcome.separation["schema_pass_portable_fail_preserved"] is True


def test_missing_binary_and_missing_ir_are_not_evaluated_never_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(binary=tmp_path / "absent-checker")
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(
        config,
        workspace=tmp_path,
        vectors=_selected(config, "M01-valid-product", "M12-missing-ir"),
    )
    assert not config.binary_available
    assert not outcome.failed
    assert outcome.exit_code == 2
    assert "INCOMPLETE" in outcome.verdict()

    binary_cells = [
        cell
        for cell in outcome.cells
        if cell.layer is Layer.BINARY and cell.vector == "M01-valid-product"
    ]
    assert binary_cells[0].status is CellStatus.NOT_EVALUATED
    assert "binary absent" in binary_cells[0].detail

    missing_ir_cells = [cell for cell in outcome.cells if cell.vector == "M12-missing-ir"]
    assert len(missing_ir_cells) == 4
    assert all(cell.status is CellStatus.NOT_EVALUATED for cell in missing_ir_cells)
    assert outcome.separation["missing_prerequisite_never_pass"] is True


def test_wire_valid_host_denial_is_host_layer_not_wire_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config()
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(config, workspace=tmp_path, vectors=_selected(config, "M01-valid-product"))
    host_cells = [cell for cell in outcome.cells if cell.layer is Layer.HOST]
    wire_cells = [
        cell
        for cell in outcome.cells
        if cell.vector == "M01-valid-product" and cell.layer is not Layer.HOST
    ]

    assert len(host_cells) == 1
    assert host_cells[0].status is CellStatus.PASS
    assert host_cells[0].result == "denied"
    assert "code=DENIED" in host_cells[0].detail and "wire_error=false" in host_cells[0].detail
    assert all(cell.status is CellStatus.PASS for cell in wire_cells)
    assert outcome.separation["wire_valid_host_denial_distinct"] is True
    assert outcome.separation["host_input_digest_bound"] is True
    m01 = next(item for item in config.vectors if item.id == "M01-valid-product")
    expected_digest = hashlib.sha256(m01.path(config.root, "payload").read_bytes()).hexdigest()
    assert host_cells[0].payload_digest == expected_digest
    assert host_cells[0].payload_identity == m01.definition
    direct_workspace = tmp_path / "direct"
    direct_workspace.mkdir()
    host_probe = probe_host(config, config.host_case, direct_workspace, m01)
    assert host_probe.payload_digest == expected_digest
    assert f"payload_sha256={expected_digest}" in host_probe.detail


def test_report_is_machine_and_human_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(binary=tmp_path / "absent-checker")
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(config, workspace=tmp_path)
    report = cast(dict[str, Any], json.loads(outcome.to_json()))
    summary = outcome.summary()

    assert report["profile"] == "codology.layer-matrix/1"
    assert len(report["cells"]) == 4 * len(config.vectors) + 1
    assert report["counts"] == outcome.counts
    assert report["exit_code"] == outcome.exit_code
    assert "H01-wire-valid-without-grant" in summary
    assert "M05-ce1-int64-overflow" in summary
    assert "not_evaluated" in summary


def test_absent_binary_full_matrix_is_incomplete_not_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(binary=tmp_path / "absent-checker")
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(config, workspace=tmp_path)
    header = outcome.summary().splitlines()[2]

    assert not outcome.failed
    assert outcome.exit_code == 2
    assert "INCOMPLETE" in outcome.verdict()
    assert outcome.counts["not_evaluated"] == 17
    assert not any(value is False for value in outcome.separation.values())
    assert "binary: absent-checker" in header and "[absent]" in header
    assert "native/rust/target/release/codology-checker.exe" not in header


def test_absent_sdk_full_matrix_is_incomplete_not_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config(sdk_module=tmp_path / "absent-index.js")
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    outcome = run_matrix(config, workspace=tmp_path)
    header = outcome.summary().splitlines()[2]

    assert not outcome.failed
    assert outcome.exit_code == 2
    assert "INCOMPLETE" in outcome.verdict()
    assert outcome.counts["not_evaluated"] == 17
    assert not any(value is False for value in outcome.separation.values())
    assert "SDK: absent-index.js [absent]" in header


def test_evaluated_portable_mismatch_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config()

    def _mismatch_observation(active: Any, vector: Vector) -> Observation:
        if vector.id == "M05-ce1-int64-overflow":
            return Observation(CellStatus.FAIL, "valid", "contract mismatch", "fail")
        return _cli_observation(active, vector)

    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _mismatch_observation)
    outcome = run_matrix(
        config, workspace=tmp_path, vectors=_selected(config, "M05-ce1-int64-overflow")
    )

    assert outcome.exit_code == 1
    assert "FAILED" in outcome.verdict()
    assert outcome.separation["schema_pass_portable_fail_preserved"] is False
    assert any(
        cell.vector == "M05-ce1-int64-overflow"
        and cell.layer is Layer.CLI
        and cell.status is CellStatus.FAIL
        for cell in outcome.cells
    )


def test_tampered_m01_payload_is_not_evaluated_at_host_wire_stage(tmp_path: Path) -> None:
    config = load_config()
    m01 = next(item for item in config.vectors if item.id == "M01-valid-product")
    original = m01.path(config.root, "payload").read_text("utf8")
    tampered_bytes = original.replace('"seq": "1"', '"seq": "9223372036854775808"').encode("utf8")
    assert tampered_bytes != original.encode("utf8")
    tampered_path = tmp_path / "tampered-m01.json"
    tampered_path.write_bytes(tampered_bytes)
    tampered_vector = replace(m01, payload=str(tampered_path))
    tampered_digest = hashlib.sha256(tampered_bytes).hexdigest()

    observation = probe_host(config, config.host_case, tmp_path, tampered_vector)
    assert observation.status is CellStatus.NOT_EVALUATED
    assert observation.payload_digest == tampered_digest
    assert "rejected at portable stage" in observation.detail
    assert "invalid_value@/fields/seq" in observation.detail
    assert "code=DENIED" not in observation.detail

    ce1 = next(item for item in config.vectors if item.id == "M05-ce1-int64-overflow")
    distorted = replace(
        config,
        vectors=tuple(
            replace(vector, expect=ce1.expect, payload=str(tampered_path))
            if vector.id == "M01-valid-product"
            else vector
            for vector in config.vectors
        ),
    )
    outcome = run_matrix(distorted, workspace=tmp_path)
    host_cell = next(cell for cell in outcome.cells if cell.layer is Layer.HOST)
    assert host_cell.status is CellStatus.NOT_EVALUATED
    assert host_cell.payload_digest == tampered_digest
    assert outcome.separation["host_input_digest_bound"] is True
    assert outcome.separation["wire_valid_host_denial_distinct"] is None
    assert outcome.exit_code == 2


@pytest.mark.parametrize("missing_key", ["payload", "ir"])
def test_missing_m01_prerequisite_keeps_matrix_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_key: str
) -> None:
    config = load_config()
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)
    absent = str(tmp_path / f"absent-m01-{missing_key}.json")
    distorted = replace(
        config,
        vectors=tuple(
            replace(vector, **{missing_key: absent}) if vector.id == "M01-valid-product" else vector
            for vector in config.vectors
        ),
    )
    outcome = run_matrix(distorted, workspace=tmp_path)
    host_cell = next(cell for cell in outcome.cells if cell.layer is Layer.HOST)
    report = cast(dict[str, Any], json.loads(outcome.to_json()))

    assert host_cell.status is CellStatus.NOT_EVALUATED
    assert f"missing {missing_key}" in host_cell.detail
    assert host_cell.payload_digest is None
    assert not outcome.failed
    assert outcome.exit_code == 2
    assert "INCOMPLETE" in outcome.verdict()
    assert outcome.separation["host_input_digest_bound"] is None
    assert outcome.separation["wire_valid_host_denial_distinct"] is None
    assert len(report["cells"]) == 4 * len(distorted.vectors) + 1


def test_mismatched_host_digest_violates_separation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = load_config()
    monkeypatch.setattr("conformance.layer_matrix.runner.probe_cli", _cli_observation)

    def _wrong_digest_host(
        active: Any, host_case: Any, workspace: Path, wire_vector: Vector
    ) -> Observation:
        return Observation(
            CellStatus.PASS,
            "denied",
            "code=DENIED layer=host wire_error=false",
            "pass",
            "0" * 64,
            wire_vector.definition,
        )

    monkeypatch.setattr("conformance.layer_matrix.runner.probe_host", _wrong_digest_host)
    outcome = run_matrix(config, workspace=tmp_path, vectors=_selected(config, "M01-valid-product"))

    assert outcome.separation["host_input_digest_bound"] is False
    assert outcome.separation["wire_valid_host_denial_distinct"] is False
    assert outcome.exit_code == 1
    assert "FAILED" in outcome.verdict()
