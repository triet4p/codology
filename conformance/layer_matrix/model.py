"""Contract vector model and configuration for the layered check matrix."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

MATRIX_PROFILE = "codology.layer-matrix/1"
DEFAULT_IR = "tests/fixtures/structural-ir-v2-codec.json"
DEFAULT_DEFINITION = "domain.product@1.0.0"
BINARY_ENV = "CODOLOGY_CHECKER_BINARY"
DEFAULT_BINARY = "native/rust/target/release/codology-checker"
DEFAULT_SDK_PROBE = "conformance/layer_matrix/sdk_probe.mjs"
DEFAULT_SDK_MODULE = "native/typescript/ir/dist/index.js"
REPO_ROOT = Path(__file__).resolve().parents[2]


class Layer(StrEnum):
    """Validation surfaces reported independently by the matrix."""

    SCHEMA = "schema"
    CLI = "cli"
    BINARY = "binary"
    SDK = "sdk"
    HOST = "host"


WIRE_LAYERS: tuple[Layer, ...] = (Layer.SCHEMA, Layer.CLI, Layer.BINARY, Layer.SDK)
ALL_LAYERS: tuple[Layer, ...] = WIRE_LAYERS + (Layer.HOST,)


class CellStatus(StrEnum):
    """Outcome of one vector on one layer, including honest non-evaluation."""

    PASS = "pass"
    FAIL = "fail"
    NOT_EVALUATED = "not_evaluated"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True, slots=True)
class Vector:
    """One contract-authored input with independent per-layer expectations."""

    id: str
    category: str
    contract_ref: str
    payload: str
    ir: str
    definition: str
    expect: dict[Layer, str | dict[str, Any]]

    def path(self, root: Path, key: str) -> Path:
        return root / getattr(self, key)


@dataclass(frozen=True, slots=True)
class HostCase:
    """Wire-valid input paired with a host action that has no grant."""

    id: str
    category: str
    contract_ref: str
    wire_vector: str
    expect: dict[str, Any]


@dataclass(frozen=True, slots=True)
class MatrixConfig:
    """Resolved inputs and tool paths for one matrix run."""

    root: Path
    ir: str
    definition: str
    binary: Path
    binary_env: str
    sdk_probe: Path
    sdk_module: Path
    vectors: tuple[Vector, ...]
    host_case: HostCase

    @property
    def binary_available(self) -> bool:
        return self.binary.is_file()

    @property
    def binary_label(self) -> str:
        """Portable display name; never emit a machine-specific absolute path."""
        try:
            return self.binary.relative_to(self.root).as_posix()
        except ValueError:
            return self.binary.name

    @property
    def sdk_label(self) -> str:
        """Portable display name; never emit a machine-specific absolute path."""
        try:
            return self.sdk_module.relative_to(self.root).as_posix()
        except ValueError:
            return self.sdk_module.name

    @property
    def sdk_available(self) -> bool:
        return self.sdk_module.is_file() and shutil.which("node") is not None


def _resolve_binary(root: Path, override: Path | None) -> Path:
    candidate = override
    if candidate is None:
        env_value = os.environ.get(BINARY_ENV)
        candidate = Path(env_value) if env_value else root / DEFAULT_BINARY
    if candidate.suffix == "" and os.name == "nt":
        candidate = candidate.with_suffix(".exe")
    if candidate.is_file() or candidate.is_absolute():
        return candidate
    located = shutil.which(str(candidate))
    return Path(located) if located is not None else root / candidate


def load_config(
    root: Path | None = None,
    *,
    binary: Path | None = None,
    sdk_module: Path | None = None,
) -> MatrixConfig:
    """Read the contract vector document and resolve optional tool paths."""
    base = root if root is not None else REPO_ROOT
    document = cast(
        dict[str, Any],
        json.loads((base / "conformance" / "layer_matrix" / "vectors.json").read_text("utf8")),
    )
    ir = cast(str, document["ir"])
    definition = cast(str, document["definition"])
    vectors: list[Vector] = []
    for raw in cast(list[dict[str, Any]], document["vectors"]):
        expect = {
            Layer(key): cast("str | dict[str, Any]", value)
            for key, value in cast(Mapping[str, Any], raw["expect"]).items()
        }
        vectors.append(
            Vector(
                id=cast(str, raw["id"]),
                category=cast(str, raw["category"]),
                contract_ref=cast(str, raw["contractRef"]),
                payload=cast(str, raw["payload"]),
                ir=cast(str, raw.get("ir", ir)),
                definition=cast(str, raw.get("definition", definition)),
                expect=expect,
            )
        )
    raw_host = cast(dict[str, Any], document["hostCase"])
    host_case = HostCase(
        id=cast(str, raw_host["id"]),
        category=cast(str, raw_host["category"]),
        contract_ref=cast(str, raw_host["contractRef"]),
        wire_vector=cast(str, raw_host["wireVector"]),
        expect=cast(dict[str, Any], raw_host["expect"]),
    )
    return MatrixConfig(
        root=base,
        ir=ir,
        definition=definition,
        binary=_resolve_binary(base, binary),
        binary_env=cast(str, document["binaryEnv"]),
        sdk_probe=base / cast(str, document["sdkProbe"]),
        sdk_module=(sdk_module if sdk_module is not None else base / DEFAULT_SDK_MODULE),
        vectors=tuple(vectors),
        host_case=host_case,
    )


__all__ = [
    "ALL_LAYERS",
    "BINARY_ENV",
    "DEFAULT_BINARY",
    "DEFAULT_DEFINITION",
    "DEFAULT_IR",
    "DEFAULT_SDK_MODULE",
    "DEFAULT_SDK_PROBE",
    "MATRIX_PROFILE",
    "REPO_ROOT",
    "CellStatus",
    "HostCase",
    "Layer",
    "MatrixConfig",
    "Vector",
    "WIRE_LAYERS",
    "load_config",
]
