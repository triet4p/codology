"""End-to-end proofs for the full generated-package lane and local-only consumers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from codology import generate_package
from codology.author.package_verify import MANIFEST_NAME
from tests.test_rust_codec_gen import (
    CONSUMER_SOURCE as RUST_CONSUMER_SOURCE,
)
from tests.test_rust_codec_gen import (
    _expected_canonical_wire as rust_expected_canonical_wire,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_rust_codec_gen import (
    _invalid_cases as rust_invalid_cases,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_rust_codec_gen import (
    _valid_wire as rust_valid_wire,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_ts_codec_gen import (
    CONSUMER_SOURCE as TS_CONSUMER_SOURCE,
)
from tests.test_ts_codec_gen import (
    _expected_canonical_wire as ts_expected_canonical_wire,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_ts_codec_gen import (
    _rejection_cases as ts_rejection_cases,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_ts_codec_gen import (
    _valid_wire as ts_valid_wire,  # pyright: ignore[reportPrivateUsage]
)

ROOT = Path(__file__).resolve().parents[1]
CODEC_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
RUST_IR_DEP = ROOT / "native" / "rust" / "ir"
TS_IR_DEP = ROOT / "native" / "typescript" / "ir"
TS_TYPES = ROOT / "native" / "typescript" / "node_modules" / "@types"
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"
NODE = shutil.which("node")
CARGO = shutil.which("cargo")


def _scratch(prefix: str) -> Path:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=scratch_root))


def _snapshot(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    visited: set[str] = {os.path.normcase(str(root.resolve()))}
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        for item in sorted(current.iterdir()):
            resolved = os.path.normcase(str(item.resolve()))
            if item.is_dir():
                if resolved not in visited:
                    visited.add(resolved)
                    stack.append(item)
            elif item.is_file() and not item.is_symlink():
                files[item.relative_to(root).as_posix()] = item.read_bytes()
    return files


def _cli(
    *arguments: str, env: dict[str, str] | None = None, timeout: float | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "codology.author.cli", *arguments],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def _generate(
    ir: Path,
    target: str,
    out: Path,
    *extra: str,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return _cli(
        "generate",
        "--ir",
        str(ir),
        "--target",
        target,
        "--out",
        str(out),
        "--json",
        *extra,
        env=env,
        timeout=timeout,
    )


def _verify(
    ir: Path,
    target: str,
    out: Path,
    *extra: str,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return _cli(
        "verify",
        "--ir",
        str(ir),
        "--target",
        target,
        "--out",
        str(out),
        "--json",
        *extra,
        env=env,
        timeout=timeout,
    )


def _assert_no_absolute_text(root: Path, snapshot: dict[str, bytes] | None = None) -> None:
    files = snapshot if snapshot is not None else _snapshot(root)
    root_text = str(root.resolve())
    drive = re.compile(r"[A-Za-z]:[\\/]")
    for relative, content in files.items():
        assert root_text.encode() not in content, relative
        assert not drive.search(content.decode("utf-8", errors="ignore")), relative


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_two_path_regeneration_is_byte_identical_including_manifest(target: str) -> None:
    scratch = _scratch("package-lane-paths-")
    try:
        first = scratch / "machine-a" / "deep" / "nested" / "workspace" / "package"
        second = scratch / "machine-b" / "alpha" / "beta" / "gamma" / "delta" / "package"
        options = (
            "--option",
            "include_source_ir=true",
            "--option",
            "package_label=portable-lane",
        )
        first_env = dict(os.environ, PYTHONHASHSEED="1")
        second_env = dict(os.environ, PYTHONHASHSEED="7")
        left = _generate(
            CODEC_IR, target, first, "--manifest", MANIFEST_NAME, *options, env=first_env
        )
        right = _generate(
            CODEC_IR, target, second, "--manifest", MANIFEST_NAME, *options, env=second_env
        )

        assert left.returncode == 0, left.stderr
        assert right.returncode == 0, right.stderr
        assert left.stdout == right.stdout
        assert left.stderr == b"" and right.stderr == b""

        left_files = _snapshot(first)
        right_files = _snapshot(second)
        assert left_files == right_files
        assert MANIFEST_NAME in left_files
        assert "source-ir.json" in left_files
        expected = generate_package(
            CODEC_IR.read_bytes(),
            target=target,
            options={"include_source_ir": True, "package_label": "portable-lane"},
        )
        assert json.loads(left.stdout)["package_digest"] == expected.digest
        assert json.loads(left_files[MANIFEST_NAME])["package_digest"] == expected.digest
        assert json.loads(left_files[MANIFEST_NAME])["metadata"] == expected.metadata.to_dict()
        _assert_no_absolute_text(first, left_files)
        _assert_no_absolute_text(second, right_files)
        assert not [item for item in scratch.rglob(".codology-generate-*")]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_verify_distinguishes_states_and_protects_handwritten_regions() -> None:
    scratch = _scratch("package-lane-verify-")
    try:
        workspace = scratch / "workspace"
        handwritten = {
            "src/handwritten.rs": b"// hand-written helper\n",
            "notes/README.md": b"local notes\n",
        }
        for relative, content in handwritten.items():
            target = workspace / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

        first = _generate(CODEC_IR, "rust", workspace, "--manifest", MANIFEST_NAME)
        assert first.returncode == 0, first.stderr
        expected = generate_package(CODEC_IR.read_bytes(), target="rust")
        assert _snapshot(workspace) == {
            **handwritten,
            **dict(expected.files),
            MANIFEST_NAME: (workspace / MANIFEST_NAME).read_bytes(),
        }

        fresh = _verify(CODEC_IR, "rust", workspace)
        assert fresh.returncode == 0
        fresh_report = json.loads(fresh.stdout)
        assert fresh_report["status"] == "fresh"
        assert fresh_report["stale"] is False
        assert fresh_report["changed_metadata"] == []
        assert fresh_report["modified_paths"] == []
        assert fresh_report["missing_paths"] == []
        assert fresh_report["handwritten_paths"] == sorted(handwritten)
        assert fresh_report["recorded_digest"] == expected.digest
        assert str(scratch).encode() not in fresh.stdout

        generated_file = workspace / "src" / "types.rs"
        original_generated = generated_file.read_bytes()
        generated_file.write_bytes(original_generated + b"\n// local edit\n")
        modified = _verify(CODEC_IR, "rust", workspace)
        assert modified.returncode == 1
        modified_report = json.loads(modified.stdout)
        assert modified_report["status"] == "modified"
        assert modified_report["stale"] is False
        assert modified_report["modified_paths"] == ["src/types.rs"]

        before_refusal = _snapshot(workspace)
        refused = _generate(CODEC_IR, "rust", workspace, "--manifest", MANIFEST_NAME)
        assert refused.returncode == 2
        assert json.loads(refused.stdout)["code"] == "generated_file_modified"
        assert json.loads(refused.stdout)["path"] == "src/types.rs"
        assert (
            json.loads(refused.stdout)["details"]["actual_sha256"]
            == hashlib.sha256(generated_file.read_bytes()).hexdigest()
        )
        assert _snapshot(workspace) == before_refusal
        assert str(scratch).encode() not in refused.stdout

        generated_file.write_bytes(original_generated)
        edited_handwritten = b"// hand-written helper\nextra note\n"
        (workspace / "src" / "handwritten.rs").write_bytes(edited_handwritten)
        options = ("--option", "package_label=relabelled")
        regenerated = _generate(CODEC_IR, "rust", workspace, "--manifest", MANIFEST_NAME, *options)
        assert regenerated.returncode == 0, regenerated.stderr
        expected_relabelled = generate_package(
            CODEC_IR.read_bytes(), target="rust", options={"package_label": "relabelled"}
        )
        assert (workspace / "src" / "handwritten.rs").read_bytes() == edited_handwritten
        assert (workspace / "notes" / "README.md").read_bytes() == handwritten["notes/README.md"]
        assert (workspace / "src" / "types.rs").read_bytes() == expected_relabelled.files[
            "src/types.rs"
        ]
        assert _verify(CODEC_IR, "rust", workspace, *options).returncode == 0
        assert (
            json.loads(_verify(CODEC_IR, "rust", workspace, *options).stdout)["status"] == "fresh"
        )
        options_stale = json.loads(_verify(CODEC_IR, "rust", workspace).stdout)
        assert options_stale["status"] == "stale"
        assert options_stale["stale"] is True
        assert "options" in options_stale["changed_metadata"]

        changed_ir = scratch / "changed-ir.json"
        changed_ir.write_bytes(
            CODEC_IR.read_bytes().replace(b"domain.catalog", b"domain.catalogue")
        )
        before_stale = _snapshot(workspace)
        stale = _verify(changed_ir, "rust", workspace, *options)
        assert stale.returncode == 1
        stale_report = json.loads(stale.stdout)
        assert stale_report["status"] == "stale"
        assert stale_report["stale"] is True
        assert "source_ir_sha256" in stale_report["changed_metadata"]
        assert stale_report["modified_paths"] == []
        assert _snapshot(workspace) == before_stale

        updated = _generate(changed_ir, "rust", workspace, "--manifest", MANIFEST_NAME, *options)
        assert updated.returncode == 0, updated.stderr
        assert (workspace / "src" / "handwritten.rs").read_bytes() == edited_handwritten
        assert (
            json.loads(_verify(changed_ir, "rust", workspace, *options).stdout)["status"] == "fresh"
        )

        (workspace / "src" / "codec.rs").unlink()
        missing = _verify(changed_ir, "rust", workspace, *options)
        assert missing.returncode == 1
        assert json.loads(missing.stdout)["status"] == "missing"
        assert json.loads(missing.stdout)["missing_paths"] == ["src/codec.rs"]
        restored = _generate(changed_ir, "rust", workspace, "--manifest", MANIFEST_NAME, *options)
        assert restored.returncode == 0, restored.stderr
        assert (
            json.loads(_verify(changed_ir, "rust", workspace, *options).stdout)["status"] == "fresh"
        )

        (workspace / MANIFEST_NAME).write_bytes(b"{corrupt")
        bad_manifest = _verify(changed_ir, "rust", workspace, *options)
        assert bad_manifest.returncode == 2
        assert json.loads(bad_manifest.stdout)["code"] == "invalid_manifest"
        assert str(scratch).encode() not in bad_manifest.stdout
        assert (
            _cli("verify", "--json", "--ir", str(changed_ir), "--out", str(workspace)).returncode
            == 2
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_regeneration_refuses_untracked_preexisting_output_paths() -> None:
    scratch = _scratch("package-lane-collision-")
    try:
        workspace = scratch / "workspace"
        first = _generate(CODEC_IR, "rust", workspace, "--manifest", MANIFEST_NAME)
        assert first.returncode == 0, first.stderr

        handwritten_ir = b"hand-written payload\n"
        (workspace / "source-ir.json").write_bytes(handwritten_ir)
        before = _snapshot(workspace)
        refused = _generate(
            CODEC_IR,
            "rust",
            workspace,
            "--manifest",
            MANIFEST_NAME,
            "--option",
            "include_source_ir=true",
        )
        assert refused.returncode == 2
        diagnostic = json.loads(refused.stdout)
        assert diagnostic["code"] == "generated_file_modified"
        assert diagnostic["path"] == "source-ir.json"
        assert diagnostic["details"]["reason"] == "untracked_collision"
        assert diagnostic["details"]["actual_sha256"] == hashlib.sha256(handwritten_ir).hexdigest()
        assert _snapshot(workspace) == before
        assert str(scratch).encode() not in refused.stdout

        # Same rule on an ordinary generated output path absent from a prior manifest.
        other = scratch / "untracked-normal-path"
        seeded = _generate(CODEC_IR, "rust", other, "--manifest", MANIFEST_NAME)
        assert seeded.returncode == 0, seeded.stderr
        manifest_path = other / MANIFEST_NAME
        manifest_data = json.loads(manifest_path.read_bytes())
        del manifest_data["files"]["src/types.rs"]
        manifest_path.write_bytes(json.dumps(manifest_data).encode("utf-8"))
        hand_written = b"// hand-written types\n"
        (other / "src" / "types.rs").write_bytes(hand_written)
        sentinel = other / "notes.txt"
        sentinel.write_bytes(b"local notes\n")
        before_other = _snapshot(other)
        collision = _generate(CODEC_IR, "rust", other, "--manifest", MANIFEST_NAME)
        assert collision.returncode == 2
        assert json.loads(collision.stdout)["path"] == "src/types.rs"
        assert json.loads(collision.stdout)["details"]["reason"] == "untracked_collision"
        assert _snapshot(other) == before_other
        assert not [item for item in scratch.rglob(".codology-generate-*")]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_auto_discovered_manifest_is_refreshed_and_explicit_path_is_unchanged() -> None:
    scratch = _scratch("package-lane-manifest-discovery-")
    try:
        workspace = scratch / "workspace"
        first = _generate(CODEC_IR, "rust", workspace, "--manifest", MANIFEST_NAME)
        assert first.returncode == 0, first.stderr

        option = ("--option", "rust_ir_dependency_path=../other-ir")
        second = _generate(CODEC_IR, "rust", workspace, *option)
        assert second.returncode == 0, second.stderr
        expected = generate_package(
            CODEC_IR.read_bytes(), target="rust", options={"rust_ir_dependency_path": "../other-ir"}
        )
        assert json.loads(second.stdout)["package_digest"] == expected.digest
        assert (
            json.loads((workspace / MANIFEST_NAME).read_bytes())["package_digest"]
            == expected.digest
        )
        verified = _verify(CODEC_IR, "rust", workspace, *option)
        assert verified.returncode == 0
        assert json.loads(verified.stdout)["status"] == "fresh"
        third = _generate(CODEC_IR, "rust", workspace, *option)
        assert third.returncode == 0, third.stderr

        # Explicit --manifest path keeps its own provenance; no default is created.
        explicit = scratch / "explicit"
        custom = "metadata/custom.json"
        seeded = _generate(CODEC_IR, "rust", explicit, "--manifest", custom)
        assert seeded.returncode == 0, seeded.stderr
        explicit_change = _generate(CODEC_IR, "rust", explicit, "--manifest", custom, *option)
        assert explicit_change.returncode == 0, explicit_change.stderr
        assert not (explicit / MANIFEST_NAME).exists()
        fresh_explicit = _verify(CODEC_IR, "rust", explicit, "--manifest", custom, *option)
        assert fresh_explicit.returncode == 0
        assert json.loads(fresh_explicit.stdout)["status"] == "fresh"
        # Explicit path keeps its own provenance; omitting it uses path-based writes.
        plain_change = _generate(CODEC_IR, "rust", explicit, *option)
        assert plain_change.returncode == 0, plain_change.stderr
        assert not (explicit / MANIFEST_NAME).exists()
        still_fresh = _verify(CODEC_IR, "rust", explicit, "--manifest", custom, *option)
        assert still_fresh.returncode == 0
        assert json.loads(still_fresh.stdout)["status"] == "fresh"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize(
    ("target", "manifest_path", "include_ir"),
    [
        ("rust", "Cargo.toml", False),
        ("rust", "cargo.toml", False),
        ("rust", "CARGO.TOML", False),
        ("rust", "Cargo.Toml", False),
        ("rust", "Cargo.toml.", False),
        ("rust", "Cargo.toml ", False),
        ("rust", "cargo.toml.  ", False),
        ("rust", "Cargo.Toml. ", False),
        ("rust", "src/lib.rs", False),
        ("rust", "src/types.rs", False),
        ("rust", "SRC/Types.RS", False),
        ("rust", "SRC. /Types.RS.", False),
        ("rust", "src/codec.rs", False),
        ("rust", "source-ir.json", True),
        ("rust", "SOURCE-IR.JSON", True),
        ("rust", "SOURCE-IR.JSON... ", True),
        ("typescript", "package.json", False),
        ("typescript", "PACKAGE.JSON", False),
        ("typescript", "Package.Json", False),
        ("typescript", "package.json.", False),
        ("typescript", "PACKAGE.JSON ", False),
        ("typescript", "domain.ts", False),
        ("typescript", "DOMAIN.TS", False),
        ("typescript", "DOMAIN.TS..", False),
        ("typescript", "codec.ts", False),
        ("typescript", "CODEC.TS", False),
        ("typescript", "codec.ts. ", False),
        ("typescript", "source-ir.json", True),
        ("typescript", "Source-Ir.Json", True),
        ("typescript", "Source-Ir.Json. ", True),
    ],
)
def test_manifest_path_collision_with_generated_files_is_refused(
    target: str, manifest_path: str, include_ir: bool
) -> None:
    scratch = _scratch("package-lane-manifest-collision-")
    try:
        options = ("--option", "include_source_ir=true") if include_ir else ()
        workspace = scratch / "workspace"
        seeded = _generate(CODEC_IR, target, workspace, "--manifest", MANIFEST_NAME, *options)
        assert seeded.returncode == 0, seeded.stderr
        before = _snapshot(workspace)

        refused = _generate(CODEC_IR, target, workspace, "--manifest", manifest_path, *options)
        assert refused.returncode == 1
        diagnostic = json.loads(refused.stdout)
        assert diagnostic["code"] == "invalid_arguments"
        assert diagnostic["path"] == "manifest"
        assert diagnostic["details"]["reason"] == "output_path_collision"
        assert str(scratch).encode() not in refused.stdout
        assert _snapshot(workspace) == before

        refused_verify = _verify(CODEC_IR, target, workspace, "--manifest", manifest_path, *options)
        assert refused_verify.returncode == 1
        assert json.loads(refused_verify.stdout) == diagnostic
        assert _snapshot(workspace) == before

        fresh = scratch / "fresh"
        fresh.mkdir()
        (fresh / "notes.txt").write_bytes(b"hand-written\n")
        before_fresh = _snapshot(fresh)
        collision = _generate(CODEC_IR, target, fresh, "--manifest", manifest_path, *options)
        assert collision.returncode == 1
        assert json.loads(collision.stdout) == diagnostic
        assert _snapshot(fresh) == before_fresh
        assert not [item for item in scratch.rglob(".codology-generate-*")]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("target", ["rust", "typescript"])
@pytest.mark.parametrize(
    "custom",
    [
        "metadata/lane.json",
        "METADATA/Lane.JSON",
        "cargo-lane.json",
        "metadata/lane.json.",
        "cargo-lane.json ",
    ],
)
def test_non_colliding_manifest_sidecar_outside_file_set_stays_fresh(
    target: str, custom: str
) -> None:
    scratch = _scratch("package-lane-valid-sidecar-")
    try:
        workspace = scratch / "workspace"
        options = ("--option", "include_source_ir=true")
        generated = _generate(CODEC_IR, target, workspace, "--manifest", custom, *options)
        assert generated.returncode == 0, generated.stderr
        assert (workspace / custom).is_file()
        assert (workspace / "source-ir.json").is_file()
        verified = _verify(CODEC_IR, target, workspace, "--manifest", custom, *options)
        assert verified.returncode == 0
        assert json.loads(verified.stdout)["status"] == "fresh"
        assert not [item for item in scratch.rglob(".codology-generate-*")]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _pythonless_env() -> dict[str, str]:
    keep = (
        "SystemRoot",
        "SystemDrive",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "APPDATA",
        "LOCALAPPDATA",
        "COMSPEC",
        "PATHEXT",
        "ProgramFiles",
        "ProgramFiles(x86)",
    )
    safe_path = [
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry
        and not any(
            (Path(entry) / name).is_file()
            for name in ("python.exe", "python", "python3.exe", "python3", "uv.exe", "uv")
        )
    ]
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["PATH"] = os.pathsep.join(safe_path)
    for name in ("python", "python3", "uv"):
        assert shutil.which(name, path=env["PATH"]) is None
    return env


def _copy_local_dep(source: Path, destination: Path) -> None:
    shutil.copytree(
        source,
        destination,
        ignore=shutil.ignore_patterns("node_modules", "__pycache__", ".tmp"),
    )


@pytest.mark.skipif(CARGO is None, reason="cargo toolchain is not installed")
def test_rust_consumer_builds_and_runs_from_isolated_local_deps() -> None:
    assert CARGO is not None
    scratch = _scratch("package-lane-rust-")
    try:
        env = _pythonless_env()
        env["CARGO_TARGET_DIR"] = str(scratch / "target")
        _copy_local_dep(RUST_IR_DEP, scratch / "deps" / "ir")
        package_dir = scratch / "package"
        generated = _generate(
            CODEC_IR,
            "rust",
            package_dir,
            "--option",
            "rust_ir_dependency_path=../deps/ir",
            env=env,
        )
        assert generated.returncode == 0, generated.stderr
        assert (package_dir / "Cargo.toml").read_text(encoding="utf-8").count(
            'path = "../deps/ir"'
        ) == 1

        consumer = scratch / "consumer"
        (consumer / "src").mkdir(parents=True)
        (consumer / "Cargo.toml").write_text(
            '[package]\nname = "isolated_consumer"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[dependencies]\ndomain_codec_package = { path = "../package" }\nserde_json = "1"\n',
            encoding="utf-8",
        )
        (consumer / "src" / "main.rs").write_text(RUST_CONSUMER_SOURCE, encoding="utf-8")

        build = subprocess.run(
            [CARGO, "build", "--offline", "--manifest-path", str(consumer / "Cargo.toml")],
            cwd=scratch,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert build.returncode == 0, build.stderr

        binary = (
            scratch
            / "target"
            / "debug"
            / ("isolated_consumer.exe" if os.name == "nt" else "isolated_consumer")
        )
        (scratch / "wire.json").write_text(json.dumps(rust_valid_wire()), encoding="utf-8")
        (scratch / "canonical.json").write_text(
            json.dumps(rust_expected_canonical_wire()), encoding="utf-8"
        )
        valid = subprocess.run(
            [str(binary), "valid", str(scratch / "wire.json"), str(scratch / "canonical.json")],
            cwd=scratch,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert valid.returncode == 0, valid.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 COMPUTE_CALLS=10"
            in valid.stdout
        )

        bad_wire, expected_path = rust_invalid_cases()["unknown_closed_enum"]
        (scratch / "bad.json").write_text(bad_wire, encoding="utf-8")
        reject = subprocess.run(
            [str(binary), "reject", str(scratch / "bad.json")],
            cwd=scratch,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert reject.returncode == 0, reject.stderr
        assert "REJECTED code=closed_enum_unknown_member path=" in reject.stdout
        assert f"path={expected_path} compute_calls=0" in reject.stdout
        _assert_no_absolute_text(package_dir)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(
    NODE is None or not TSC.is_file(), reason="TypeScript toolchain is not installed"
)
def test_typescript_consumer_compiles_and_runs_from_isolated_local_deps() -> None:
    assert NODE is not None
    scratch = _scratch("package-lane-ts-")
    try:
        env = _pythonless_env()
        package_dir = scratch / "package"
        generated = _generate(CODEC_IR, "typescript", package_dir, env=env)
        assert generated.returncode == 0, generated.stderr
        _copy_local_dep(TS_IR_DEP, package_dir / "node_modules" / "@codology" / "minimal-ir")
        _copy_local_dep(TS_TYPES / "node", scratch / "deps" / "@types" / "node")
        (package_dir / "consumer.ts").write_text(TS_CONSUMER_SOURCE, encoding="utf-8")

        compile = subprocess.run(
            [
                NODE,
                str(TSC),
                "--strict",
                "--target",
                "es2022",
                "--module",
                "nodenext",
                "--moduleResolution",
                "nodenext",
                "--exactOptionalPropertyTypes",
                "--noUncheckedIndexedAccess",
                "--skipLibCheck",
                "--types",
                "node",
                "--typeRoots",
                str(scratch / "deps" / "@types"),
                "--noEmitOnError",
                "domain.ts",
                "codec.ts",
                "consumer.ts",
            ],
            cwd=package_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert compile.returncode == 0, compile.stderr

        (package_dir / "wire.json").write_text(json.dumps(ts_valid_wire()), encoding="utf-8")
        (package_dir / "canonical.json").write_text(
            json.dumps(ts_expected_canonical_wire()), encoding="utf-8"
        )
        valid = subprocess.run(
            [NODE, "consumer.js", "valid", "wire.json", "canonical.json"],
            cwd=package_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert valid.returncode == 0, valid.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 COMPUTE_CALLS=10"
            in valid.stdout
        )
        assert "PRESENCE_OK" in valid.stdout

        label, expected_code, expected_path, payload = ts_rejection_cases()[0]
        del label
        case_path = package_dir / "case.json"
        case_path.write_text(
            payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8"
        )
        reject = subprocess.run(
            [NODE, "consumer.js", "reject", "case.json"],
            cwd=package_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert reject.returncode == 0, reject.stderr
        assert (
            f"REJECTED code={expected_code} path={expected_path} compute_calls=0" in reject.stdout
        )
        _assert_no_absolute_text(package_dir)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_generated_packages_and_local_deps_invoke_no_python_or_hidden_hooks() -> None:
    python_hook = re.compile(
        r"(?i)\bpython\d?\b|subprocess|child_process|execSync|spawnSync|Command::new|os\.system"
    )
    target_files: dict[str, list[Path]] = {
        "rust": [
            *sorted((RUST_IR_DEP / "src").rglob("*.rs")),
            RUST_IR_DEP / "Cargo.toml",
        ],
        "typescript": [
            *(
                path
                for path in sorted((TS_IR_DEP / "dist").rglob("*.js"))
                if not path.name.endswith(".test.js")
            ),
            *(
                path
                for path in sorted((TS_IR_DEP / "dist").rglob("*.d.ts"))
                if not path.name.endswith(".test.d.ts")
            ),
            TS_IR_DEP / "package.json",
        ],
    }
    for target, files in target_files.items():
        package = generate_package(CODEC_IR.read_bytes(), target=target)
        assert list(package.files)
        for relative, content in package.files.items():
            text = content.decode("utf-8")
            assert python_hook.search(text) is None, f"{target}:{relative}"
            assert "import codology" not in text and "from codology" not in text
        for path in files:
            text = path.read_text(encoding="utf-8")
            assert python_hook.search(text) is None, path.relative_to(ROOT).as_posix()
        manifest = json.loads(package.files["package.json"]) if target == "typescript" else None
        if manifest is not None:
            assert not (set(manifest) & {"scripts", "preinstall", "postinstall"})
        else:
            cargo = package.files["Cargo.toml"].decode("utf-8")
            assert "[build-dependencies]" not in cargo and "build =" not in cargo


def test_historical_generated_packages_and_pins_are_intact() -> None:
    raw = CODEC_IR.read_bytes()
    assert generate_package(raw, target="rust").digest == (
        "de30fb6db0abc856ea59441a7e44ab4d7cbf60a52146ca7ed50cc3ee35a00886"
    )
    assert generate_package(raw, target="typescript").digest == (
        "c940cbc2532df8117fca4af60b2cf72b6a0759accd38ca244532bb1d4fedbe11"
    )
    pinned = {
        "src/codology/author/rust_domain_gen.py": (
            "1683821d558445bb6b66572729c8d3ceb0b730affbf3f65a884b674ff1fbff44"
        ),
        "src/codology/author/ts_domain_gen.py": (
            "9a5417c2556dce46a6fdadae4f79f57eb14eba3f872c3d990b2242d0eca6e2d1"
        ),
        "native/rust/generated/replenishment-domain/src/lib.rs": (
            "216655021788e62904ddf3120ab1a7ad91c88ce0217a0ecc18b01e97fa3dd687"
        ),
        "native/typescript/generated/replenishment-domain/src/index.ts": (
            "814594c4cf04470de51eca75c0ed725f25b7ed30c9b1612d72c2717b9455e177"
        ),
        "conformance/rust-consumer-a/manifest.json": (
            "dbbfe30159f3ebc2e2d7b3b2932784f09b4d553dedda33ed9f3c59283770e1cf"
        ),
        "conformance/typescript-consumer-a/manifest.json": (
            "9b5cf1bab80fb7f77f46f6a809010e01707c13a283c9561455e26cc49de346a2"
        ),
        "conformance/evolution/manifest.json": (
            "08b4991b2d00a9e5f9d5613747601e62998bba73b97116419b648e865d19f5fb"
        ),
    }
    for relative, digest in pinned.items():
        assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == digest
