"""Layered check matrix for the shared conformance lane.

Each vector carries contract-authored expectations per surface. Missing IR,
binary or SDK prerequisites are reported as ``not_evaluated`` and never as a
pass; host authority denial is recorded on the host layer, not as a wire error.
"""

from __future__ import annotations

from conformance.layer_matrix.model import (
    ALL_LAYERS,
    BINARY_ENV,
    MATRIX_PROFILE,
    WIRE_LAYERS,
    CellStatus,
    Layer,
    MatrixConfig,
    Vector,
    load_config,
)
from conformance.layer_matrix.runner import MatrixOutcome, run_matrix

__all__ = [
    "ALL_LAYERS",
    "BINARY_ENV",
    "MATRIX_PROFILE",
    "WIRE_LAYERS",
    "CellStatus",
    "Layer",
    "MatrixConfig",
    "MatrixOutcome",
    "Vector",
    "load_config",
    "run_matrix",
]
