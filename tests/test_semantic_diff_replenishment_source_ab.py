"""Source-compatibility measurement: verbatim frozen A callers x generated B packages."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest
from test_semantic_diff_replenishment_full_a import (
    _FrozenA,
    _obj,
    _run,
)
from test_semantic_diff_replenishment_full_a import (
    frozen_a as frozen_a_baseline,
)

__all__ = ["frozen_a_baseline"]

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
FULL_A = PIN / "a-full"
A_WIRE_IR = PIN / "a" / "wire.ir.json"
B_WIRE_IR = PIN / "b" / "wire.ir.json"

RUST_CALLER = "native/rust/consumer/src/main.rs"
TS_CALLER = "native/typescript/consumer/src/main.ts"
RUST_DOMAIN = "native/rust/generated/replenishment-domain/src/lib.rs"
TS_DOMAIN = "native/typescript/generated/replenishment-domain/src/index.ts"

type _Object = dict[str, object]


@dataclass(frozen=True, slots=True)
class _CompileCase:
    """One compile/type-check of the verbatim A caller against one domain package."""

    target: str
    package: str
    returncode: int
    stdout: str
    stderr: str
    command: list[str]
    cwd: Path
    caller_sha256: str
    domain_sha256: str


@dataclass(frozen=True, slots=True)
class _SourceAb:
    """Frozen A baseline plus A/B compile outcomes for both native targets."""

    caller_digests: dict[str, str]
    generator_provenance: _Object
    cases: dict[str, _CompileCase]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_bundle_digest(bundle: _Object, relative: str, path: Path) -> str:
    expected = cast(_Object, _obj(bundle["files"])[relative])["sha256"]
    actual = _sha256(path)
    assert actual == expected, f"{relative} is not byte-exact ({actual} != {expected})"
    return actual


def _load_frozen_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _normalized_text(text: str) -> str:
    return text.replace("\r\n", "\n")


def _cargo_check(
    workspace: Path, target_dir: Path
) -> tuple[list[str], subprocess.CompletedProcess[str]]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target_dir)
    command = [
        "cargo",
        "check",
        "--locked",
        "--offline",
        "--manifest-path",
        str(workspace / "Cargo.toml"),
        "-p",
        "replenishment-consumer",
        "--bin",
        "replenishment-consumer",
    ]
    result = _run(command, workspace, env=env)
    if result.returncode != 0 and "offline" in (result.stdout + result.stderr):
        command.remove("--offline")
        result = _run(command, workspace, env=env)
    return command, result


def _copy_rust_workspace(source: Path, destination: Path) -> None:
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("target", "cargo-target", "node_modules", "dist"),
    )


def _tsc_command(
    frozen_a: _FrozenA, ts_root: Path, domain_source: Path, config_path: Path
) -> list[str]:
    config_path.write_text(
        json.dumps(
            {
                "extends": str(frozen_a.ts_root / "tsconfig.base.json"),
                "compilerOptions": {
                    "noEmit": True,
                    "baseUrl": str(frozen_a.ts_root),
                    "typeRoots": [str(frozen_a.ts_root / "node_modules" / "@types")],
                    "paths": {
                        "@codology/replenishment-domain": [str(domain_source)],
                        "@codology/minimal-ir": [
                            str(frozen_a.ts_root / "ir" / "dist" / "index.d.ts")
                        ],
                        "@codology/wire-seed": [
                            str(frozen_a.ts_root / "wire" / "dist" / "src" / "index.d.ts")
                        ],
                    },
                },
                "files": [str(frozen_a.ts_root / TS_CALLER.removeprefix("native/typescript/"))],
                "include": [],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return ["node", str(frozen_a.tsc), "--project", str(config_path)]


def _case(
    target: str,
    package: str,
    result: subprocess.CompletedProcess[str],
    command: list[str],
    cwd: Path,
    caller: Path,
    domain: Path,
) -> _CompileCase:
    return _CompileCase(
        target=target,
        package=package,
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        command=command,
        cwd=cwd,
        caller_sha256=_sha256(caller),
        domain_sha256=_sha256(domain),
    )


@pytest.fixture(scope="module")
def source_ab(
    frozen_a_baseline: _FrozenA,  # noqa: F811 - imported session fixture
    tmp_path_factory: pytest.TempPathFactory,
) -> _SourceAb:
    """Compile the verbatim A callers against frozen A and generated B domain packages."""
    work = tmp_path_factory.mktemp("source-ab")
    frozen_a = frozen_a_baseline
    rust_bundle = _read_bundle(FULL_A / "frozen-a-rust.json")
    ts_bundle = _read_bundle(FULL_A / "frozen-a-typescript.json")
    declarations_bundle = _read_bundle(FULL_A / "frozen-a-declarations.json")

    rust_caller = frozen_a.root / RUST_CALLER
    ts_caller = frozen_a.root / TS_CALLER
    caller_digests = {
        RUST_CALLER: _assert_bundle_digest(rust_bundle, RUST_CALLER, rust_caller),
        TS_CALLER: _assert_bundle_digest(ts_bundle, TS_CALLER, ts_caller),
    }

    # Frozen A-era generator sources (byte-identical to the checked-in generators).
    rust_gen = _load_frozen_module(
        "frozen_a_rust_domain_gen",
        frozen_a.root / "src/codology/author/rust_domain_gen.py",
    )
    ts_gen = _load_frozen_module(
        "frozen_a_ts_domain_gen",
        frozen_a.root / "src/codology/author/ts_domain_gen.py",
    )
    a_ir = cast(_Object, json.loads(A_WIRE_IR.read_text(encoding="utf-8")))
    b_ir = cast(_Object, json.loads(B_WIRE_IR.read_text(encoding="utf-8")))
    a_rust_generated = rust_gen.generate(a_ir)
    a_ts_generated = ts_gen.generate(a_ir)
    b_rust_generated = rust_gen.generate(b_ir)
    b_ts_generated = ts_gen.generate(b_ir)

    generator_provenance: _Object = {
        "aWireIrSha256": _sha256(A_WIRE_IR),
        "bWireIrSha256": _sha256(B_WIRE_IR),
        "rustGeneratorSha256": _sha256(frozen_a.root / "src/codology/author/rust_domain_gen.py"),
        "tsGeneratorSha256": _sha256(frozen_a.root / "src/codology/author/ts_domain_gen.py"),
        "aRustReproduced": _normalized_text(
            (frozen_a.root / RUST_DOMAIN).read_text(encoding="utf-8")
        )
        == a_rust_generated,
        "aTsReproduced": _normalized_text((frozen_a.root / TS_DOMAIN).read_text(encoding="utf-8"))
        == a_ts_generated,
    }
    assert generator_provenance["aRustReproduced"] is True
    assert generator_provenance["aTsReproduced"] is True
    assert declarations_bundle["baseCommit"] == rust_bundle["baseCommit"] == ts_bundle["baseCommit"]

    b_rust_domain = work / "generated-b" / "rust" / "lib.rs"
    b_ts_domain = work / "generated-b" / "typescript" / "index.ts"
    b_rust_domain.parent.mkdir(parents=True)
    b_ts_domain.parent.mkdir(parents=True)
    b_rust_domain.write_bytes(b_rust_generated.encode("utf-8"))
    b_ts_domain.write_bytes(b_ts_generated.encode("utf-8"))

    cargo_target = work / "cargo-target"
    cases: dict[str, _CompileCase] = {}
    try:
        for package in ("a", "b"):
            rust_work = work / f"rust-{package}"
            _copy_rust_workspace(frozen_a.root / "native/rust", rust_work)
            caller = rust_work / RUST_CALLER.removeprefix("native/rust/")
            assert (
                _assert_bundle_digest(rust_bundle, RUST_CALLER, caller)
                == caller_digests[RUST_CALLER]
            )
            domain = rust_work / RUST_DOMAIN.removeprefix("native/rust/")
            if package == "b":
                domain.write_bytes(b_rust_domain.read_bytes())
            command, result = _cargo_check(rust_work, cargo_target)
            cases[f"rust-{package}"] = _case(
                "rust", package, result, command, rust_work, caller, domain
            )

        for package, domain_source in (
            ("a", frozen_a.root / TS_DOMAIN),
            ("b", b_ts_domain),
        ):
            config = work / f"tsconfig-{package}.json"
            command = _tsc_command(frozen_a, work, domain_source, config)
            result = _run(command, frozen_a.ts_root)
            cases[f"typescript-{package}"] = _case(
                "typescript",
                package,
                result,
                command,
                frozen_a.ts_root,
                ts_caller,
                domain_source,
            )

        report_path = os.environ.get("SOURCE_AB_REPORT")
        if report_path:
            Path(report_path).write_text(
                json.dumps(
                    {
                        "callerDigests": caller_digests,
                        "generatorProvenance": generator_provenance,
                        "cases": {
                            name: {
                                "target": c.target,
                                "package": c.package,
                                "returncode": c.returncode,
                                "stdout": c.stdout,
                                "stderr": c.stderr,
                                "command": c.command,
                                "cwd": str(c.cwd),
                                "callerSha256": c.caller_sha256,
                                "domainSha256": c.domain_sha256,
                            }
                            for name, c in cases.items()
                        },
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        return _SourceAb(caller_digests, generator_provenance, cases)
    finally:
        sys.modules.pop("frozen_a_rust_domain_gen", None)
        sys.modules.pop("frozen_a_ts_domain_gen", None)


def _read_bundle(path: Path) -> _Object:
    bundle = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(bundle, dict)
    return cast(_Object, bundle)


def test_frozen_a_generator_provenance_and_b_domain_api_delta(source_ab: _SourceAb) -> None:
    """B is generated from the pinned B IR by the A-era generator; only safety_stock is added."""
    assert source_ab.caller_digests[RUST_CALLER] != ""
    assert source_ab.caller_digests[TS_CALLER] != ""
    assert source_ab.generator_provenance["aRustReproduced"] is True
    assert source_ab.generator_provenance["aTsReproduced"] is True
    assert (
        source_ab.generator_provenance["aWireIrSha256"]
        != source_ab.generator_provenance["bWireIrSha256"]
    )


def test_rust_original_a_caller_control_passes_and_b_fails_on_struct_initializer(
    source_ab: _SourceAb,
) -> None:
    control = source_ab.cases["rust-a"]
    b_case = source_ab.cases["rust-b"]
    assert control.returncode == 0, control.stderr
    assert control.caller_sha256 == source_ab.caller_digests[RUST_CALLER]
    assert b_case.caller_sha256 == source_ab.caller_digests[RUST_CALLER]
    assert b_case.domain_sha256 != control.domain_sha256

    assert b_case.returncode != 0
    diagnostics = b_case.stderr.replace("\\", "/")
    assert "error[E0063]: missing field `safety_stock` in initializer of" in diagnostics
    assert "replenishment_domain::Product" in diagnostics
    assert "consumer/src/main.rs:246:8" in diagnostics
    assert "missing `safety_stock`" in diagnostics


def test_typescript_original_a_caller_control_and_b_both_type_check(
    source_ab: _SourceAb,
) -> None:
    control = source_ab.cases["typescript-a"]
    b_case = source_ab.cases["typescript-b"]
    assert control.returncode == 0, control.stdout + control.stderr
    assert b_case.returncode == 0, b_case.stdout + b_case.stderr
    assert control.caller_sha256 == source_ab.caller_digests[TS_CALLER]
    assert b_case.caller_sha256 == source_ab.caller_digests[TS_CALLER]
    assert b_case.domain_sha256 != control.domain_sha256
    assert not b_case.stderr.strip()
