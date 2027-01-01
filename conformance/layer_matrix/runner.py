"""Run the layered check matrix and report per-layer, value-free outcomes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from conformance.layer_matrix.layers import (
    Observation,
    probe_binary,
    probe_cli,
    probe_host,
    probe_schema,
    probe_sdk,
)
from conformance.layer_matrix.model import (
    ALL_LAYERS,
    MATRIX_PROFILE,
    WIRE_LAYERS,
    CellStatus,
    Layer,
    MatrixConfig,
    Vector,
    load_config,
)

DEFAULT_WORKSPACE = Path(".tmp/conformance/matrix")


@dataclass(frozen=True, slots=True)
class MatrixCell:
    """One vector/layer cell plus its contract comparison."""

    vector: str
    layer: Layer
    status: CellStatus
    result: str
    detail: str
    expected: str | dict[str, Any]
    payload_digest: str | None = None
    payload_identity: str | None = None

    def render(self) -> str:
        if self.status is CellStatus.NOT_APPLICABLE:
            return "n/a"
        if self.status is CellStatus.NOT_EVALUATED:
            return f"NOT_EVALUATED({self.detail})"
        label = self.result
        if self.status is CellStatus.FAIL:
            label = f"FAIL({self.result}; {self.detail})"
        elif self.layer is Layer.HOST and self.payload_digest is not None:
            label = (
                f"{self.result} sha256={self.payload_digest[:12]} identity={self.payload_identity}"
            )
        elif (
            self.layer in (Layer.CLI, Layer.BINARY, Layer.SDK)
            and isinstance(self.expected, dict)
            and self.result not in ("valid", "accept")
        ):
            code = self.expected.get("code")
            path = self.expected.get("path")
            if code is not None:
                label = f"reject {code}@{path}"
        return f"{self.status.value}:{label}"


@dataclass(frozen=True, slots=True)
class MatrixOutcome:
    """All matrix cells, host separation evidence and derived gate counts."""

    config: MatrixConfig
    cells: tuple[MatrixCell, ...]
    separation: dict[str, bool | None]

    @property
    def failed(self) -> tuple[MatrixCell, ...]:
        return tuple(item for item in self.cells if item.status is CellStatus.FAIL)

    @property
    def not_evaluated(self) -> tuple[MatrixCell, ...]:
        return tuple(item for item in self.cells if item.status is CellStatus.NOT_EVALUATED)

    @property
    def counts(self) -> dict[str, int]:
        return {
            status.value: sum(1 for item in self.cells if item.status is status)
            for status in CellStatus
        }

    @property
    def exit_code(self) -> int:
        """Zero only when every evaluated cell matched its contract expectation."""
        if self.failed or any(value is False for value in self.separation.values()):
            return 1
        if self.not_evaluated:
            return 2
        return 0

    def to_json(self) -> str:
        payload: dict[str, Any] = {
            "profile": MATRIX_PROFILE,
            "ir": self.config.ir,
            "definition": self.config.definition,
            "binary": self.config.binary_label,
            "binary_available": self.config.binary_available,
            "sdk_available": self.config.sdk_available,
            "counts": self.counts,
            "separation": self.separation,
            "cells": [
                {
                    "vector": item.vector,
                    "layer": item.layer.value,
                    "status": item.status.value,
                    "result": item.result,
                    "detail": item.detail,
                    "payload_sha256": item.payload_digest,
                    "payload_identity": item.payload_identity,
                }
                for item in self.cells
            ],
            "verdict": self.verdict(),
            "exit_code": self.exit_code,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    def verdict(self) -> str:
        if self.failed or any(value is False for value in self.separation.values()):
            return "FAILED — an executed layer or separation check disagreed with the contract."
        if self.not_evaluated:
            return (
                "INCOMPLETE — evaluated layers matched the contract; missing IR, "
                "binary or SDK prerequisites were recorded as not_evaluated, never passed."
            )
        return "COMPLETE — every layer matched its contract expectation."

    def summary(self) -> str:
        """Render the matrix table, gate counts and the overall verdict."""
        config = self.config
        binary_state = "available" if config.binary_available else "absent"
        sdk_state = "available" if config.sdk_available else "absent"
        lines = [
            f"Layered check matrix ({MATRIX_PROFILE})",
            f"IR: {config.ir} · definition: {config.definition}",
            f"binary: {config.binary_label} [{binary_state}] · "
            f"SDK: {config.sdk_label} [{sdk_state}]",
            "",
            "Vector | Category | " + " | ".join(layer.value for layer in ALL_LAYERS),
        ]
        buckets: dict[str, dict[Layer, MatrixCell]] = {}
        for cell in self.cells:
            buckets.setdefault(cell.vector, {})[cell.layer] = cell
        for vector in config.vectors:
            row = buckets.get(vector.id, {})
            cells = [
                cell.render() if (cell := row.get(layer)) is not None else "n/a"
                for layer in ALL_LAYERS
            ]
            lines.append(f"{vector.id} | {vector.category} | " + " | ".join(cells))
        host_id = config.host_case.id
        host_row = buckets.get(host_id, {})
        host_cells = [
            cell.render() if (cell := host_row.get(layer)) is not None else "n/a"
            for layer in ALL_LAYERS
        ]
        lines.append(f"{host_id} | {config.host_case.category} | " + " | ".join(host_cells))
        counts = self.counts
        lines.append(
            "Gates: "
            + " ".join(
                f"{key}={counts[key]}"
                for key in ("pass", "fail", "not_evaluated", "not_applicable")
            )
        )
        lines.append(
            "Separation: "
            + " ".join(
                f"{key}={'ok' if value is True else 'violated' if value is False else 'n/a'}"
                for key, value in self.separation.items()
            )
        )
        lines.append(f"Outcome: {self.verdict()}")
        return "\n".join(lines)


def _classify(vector: Vector, layer: Layer, observation: Observation) -> MatrixCell:
    expected = vector.expect.get(layer)
    if expected is None:
        return MatrixCell(vector.id, layer, CellStatus.NOT_APPLICABLE, "n/a", "", "not_applicable")
    if observation.status is CellStatus.NOT_EVALUATED:
        return MatrixCell(
            vector.id,
            layer,
            CellStatus.NOT_EVALUATED,
            "not_evaluated",
            observation.detail,
            expected,
        )
    ok = (
        observation.result == "not_evaluated"
        if expected == "not_evaluated"
        else observation.verdict == "pass"
    )
    status = CellStatus.PASS if ok else CellStatus.FAIL
    return MatrixCell(vector.id, layer, status, observation.result, observation.detail, expected)


def run_matrix(
    config: MatrixConfig | None = None,
    *,
    workspace: Path | None = None,
    vectors: Sequence[Vector] | None = None,
) -> MatrixOutcome:
    """Execute every wire vector plus the host authority case."""
    active = config if config is not None else load_config()
    root = active.root
    scratch = workspace if workspace is not None else root / DEFAULT_WORKSPACE
    scratch.mkdir(parents=True, exist_ok=True)
    selected = tuple(active.vectors if vectors is None else vectors)
    cache: dict[tuple[str, str], Any] = {}
    cells: list[MatrixCell] = []
    wire_by_vector: dict[str, dict[Layer, MatrixCell]] = {}
    for vector in selected:
        probes: dict[Layer, Observation] = {
            Layer.SCHEMA: probe_schema(active, vector, cache),
            Layer.CLI: probe_cli(active, vector),
            Layer.BINARY: probe_binary(active, vector),
            Layer.SDK: probe_sdk(active, vector),
        }
        row = {layer: _classify(vector, layer, probes[layer]) for layer in WIRE_LAYERS}
        wire_by_vector[vector.id] = row
        cells.extend(row[layer] for layer in WIRE_LAYERS)

    wire_vector = next((item for item in selected if item.id == active.host_case.wire_vector), None)
    if wire_vector is None:
        host_observation = Observation(
            CellStatus.NOT_EVALUATED, "not_evaluated", "associated wire vector absent", None
        )
        expected_digest = None
    else:
        host_observation = probe_host(active, active.host_case, scratch, wire_vector)
        payload_path = wire_vector.path(root, "payload")
        expected_digest = (
            hashlib.sha256(payload_path.read_bytes()).hexdigest()
            if payload_path.is_file()
            else None
        )
    expected_identity = wire_vector.definition if wire_vector is not None else None
    binding_ok = (
        expected_digest is not None
        and host_observation.payload_digest == expected_digest
        and host_observation.payload_identity == expected_identity
    )
    host_expected = cast(str, active.host_case.expect["code"])
    host_ok = host_observation.verdict == "pass" and binding_ok
    if host_observation.status is CellStatus.NOT_EVALUATED:
        host_cell_status = CellStatus.NOT_EVALUATED
    else:
        host_cell_status = CellStatus.PASS if host_ok else CellStatus.FAIL
    cells.append(
        MatrixCell(
            active.host_case.id,
            Layer.HOST,
            host_cell_status,
            host_observation.result,
            host_observation.detail,
            {
                "code": host_expected,
                "execution": False,
                "wire_error": False,
                "identity": wire_vector.definition if wire_vector is not None else None,
            },
            host_observation.payload_digest,
            host_observation.payload_identity,
        )
    )
    valid_wire_row = wire_by_vector.get(active.host_case.wire_vector)
    valid_wire_pass = valid_wire_row is not None and all(
        item.status is not CellStatus.FAIL for item in valid_wire_row.values()
    )
    ce1 = next((item for item in selected if item.category == "schema_pass_portable_fail"), None)
    ce1_separation: bool | None = None
    if ce1 is not None and ce1.id in wire_by_vector:
        row = wire_by_vector[ce1.id]
        required = (row[Layer.SCHEMA], row[Layer.CLI], row[Layer.BINARY])
        if any(item.status is CellStatus.NOT_EVALUATED for item in required):
            # An unavailable prerequisite makes the gap proof indeterminate,
            # never a contract mismatch.
            ce1_separation = None
        else:
            ce1_separation = (
                row[Layer.SCHEMA].status is CellStatus.PASS
                and row[Layer.SCHEMA].result == "pass"
                and row[Layer.CLI].status is CellStatus.PASS
                and row[Layer.CLI].result == "payload_invalid"
                and row[Layer.BINARY].status is CellStatus.PASS
                and row[Layer.BINARY].result == "payload_invalid"
            )
    missing_prereq = next(
        (item for item in selected if item.category == "missing_prerequisite"), None
    )
    missing_separation: bool | None = None
    if missing_prereq is not None and missing_prereq.id in wire_by_vector:
        missing_separation = all(
            item.status is CellStatus.NOT_EVALUATED
            for item in wire_by_vector[missing_prereq.id].values()
        )
    wire_separation: bool | None = None
    if host_observation.status is CellStatus.NOT_EVALUATED:
        wire_separation = None
    elif not binding_ok or (valid_wire_row is not None and not valid_wire_pass):
        # A host denial on a different or wire-invalid payload violates the invariant.
        wire_separation = False
    elif valid_wire_row is not None and any(
        item.status is CellStatus.NOT_EVALUATED for item in valid_wire_row.values()
    ):
        wire_separation = None
    elif valid_wire_row is not None:
        wire_separation = host_ok and host_observation.result == "denied"
    separation: dict[str, bool | None] = {
        "schema_pass_portable_fail_preserved": ce1_separation,
        "wire_valid_host_denial_distinct": wire_separation,
        "missing_prerequisite_never_pass": missing_separation,
        "host_input_digest_bound": (
            binding_ok if host_observation.payload_digest is not None else None
        ),
    }
    return MatrixOutcome(active, tuple(cells), separation)


__all__ = ["DEFAULT_WORKSPACE", "MatrixCell", "MatrixOutcome", "run_matrix"]
