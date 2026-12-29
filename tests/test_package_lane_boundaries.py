"""Resolved output-root containment proofs for manifest sidecar paths."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from codology.author.package_verify import MANIFEST_NAME
from tests.test_package_lane import (
    CODEC_IR,
    ROOT,
    _generate,  # pyright: ignore[reportPrivateUsage]
    _snapshot,  # pyright: ignore[reportPrivateUsage]
    _verify,  # pyright: ignore[reportPrivateUsage]
)


def _junction(link: Path, target: Path) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert link.resolve() == target.resolve()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_manifest_parent_junction_escape_is_refused(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-junction-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        external = scratch / "external"
        internal = out / "subdir"
        out.mkdir()
        external.mkdir()
        internal.mkdir()
        (external / "sentinel.txt").write_bytes(b"outside sentinel\n")
        (out / "notes.txt").write_bytes(b"inside notes\n")
        _junction(out / "alias", external)
        before_out = _snapshot(out)
        before_external = _snapshot(external)

        refused = _generate(CODEC_IR, target, out, "--manifest", "alias/record.json")
        assert refused.returncode == 1
        diagnostic = json.loads(refused.stdout)
        assert diagnostic["code"] == "invalid_arguments"
        assert diagnostic["path"] == "manifest"
        assert diagnostic["details"]["reason"] == "manifest_outside_output"
        assert str(scratch).encode() not in refused.stdout
        assert _snapshot(out) == before_out
        assert _snapshot(external) == before_external

        refused_verify = _verify(CODEC_IR, target, out, "--manifest", "alias/record.json")
        assert refused_verify.returncode == 1
        assert json.loads(refused_verify.stdout) == diagnostic
        assert _snapshot(out) == before_out
        assert _snapshot(external) == before_external
        assert not list(scratch.glob(".codology-generate-*"))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_internal_junction_stays_inside_output_and_is_not_scanned_outside(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-internal-junction-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        external = scratch / "external"
        internal = out / "subdir"
        out.mkdir()
        external.mkdir()
        internal.mkdir()
        (external / "sentinel.txt").write_bytes(b"outside sentinel\n")
        _junction(out / "alias", external)
        _junction(out / "inside", internal)

        generated = _generate(CODEC_IR, target, out, "--manifest", "inside/record.json")
        assert generated.returncode == 0, generated.stderr
        assert (internal / "record.json").is_file()
        assert not (external / "record.json").exists()
        verified = _verify(CODEC_IR, target, out, "--manifest", "inside/record.json")
        assert verified.returncode == 0
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert "alias/sentinel.txt" not in report["handwritten_paths"]
        assert "sentinel.txt" not in report["handwritten_paths"]

        default = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME)
        assert default.returncode == 0, default.stderr
        scanned = _verify(CODEC_IR, target, out)
        assert scanned.returncode == 0
        scan_report = json.loads(scanned.stdout)
        assert scan_report["status"] == "fresh"
        assert "alias/sentinel.txt" not in scan_report["handwritten_paths"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_loop_and_duplicate_junctions_terminate_and_do_not_duplicate(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-cycles-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        (out / "notes.txt").write_bytes(b"hand written\n")
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr

        _junction(out / "loop", out)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == ["notes.txt"]

        sub = out / "sub"
        sub.mkdir()
        (sub / "child.txt").write_bytes(b"child\n")
        _junction(sub / "loop", out)
        verified_sub = _verify(CODEC_IR, target, out, timeout=15)
        assert verified_sub.returncode == 0, verified_sub.stderr
        assert json.loads(verified_sub.stdout)["handwritten_paths"] == [
            "notes.txt",
            "sub/child.txt",
        ]

        shared = out / "shared"
        shared.mkdir()
        (shared / "shared.txt").write_bytes(b"shared\n")
        _junction(out / "a", shared)
        _junction(out / "b", shared)
        verified_dup = _verify(CODEC_IR, target, out, timeout=15)
        assert verified_dup.returncode == 0, verified_dup.stderr
        paths = json.loads(verified_dup.stdout)["handwritten_paths"]
        # First in-root junction reaches the shared subtree once; the second is skipped.
        assert paths == ["a/shared.txt", "notes.txt", "sub/child.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows directory symlink privileges")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_directory_symlink_cycle_terminates(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-symcycle-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        (out / "notes.txt").write_bytes(b"hand written\n")
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        try:
            out.joinpath("symloop").symlink_to(out, target_is_directory=True)
        except OSError as error:
            pytest.skip(f"directory symlink creation unavailable: {error}")
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        assert json.loads(verified.stdout)["handwritten_paths"] == ["notes.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target,alias_source", [("rust", "src"), ("typescript", ".")])
def test_internal_junction_to_generated_files_is_not_handwritten(
    target: str, alias_source: str
) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-gen-alias-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        (out / "notes.txt").write_bytes(b"hand written\n")
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        source = out if alias_source == "." else out / alias_source
        _junction(out / "a", source)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == ["notes.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize(
    "target,alias_source,handwritten_rel,expected",
    [
        ("rust", "src", "src/local.rs", ["a/local.rs", "notes.txt"]),
        ("typescript", ".", "local.txt", ["local.txt", "notes.txt"]),
    ],
)
def test_mixed_alias_reports_true_handwritten_once(
    target: str, alias_source: str, handwritten_rel: str, expected: list[str]
) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-mixed-alias-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        (out / "notes.txt").write_bytes(b"hand written\n")
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        (out / handwritten_rel).write_bytes(b"true hand written\n")
        source = out if alias_source == "." else out / alias_source
        _junction(out / "a", source)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == expected
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_nested_alias_reports_lexically_first_path(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-nested-alias-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        shared = out / "a" / "shared"
        shared.mkdir(parents=True)
        (shared / "notes.txt").write_bytes(b"hand written\n")
        _junction(out / "b", shared)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == ["a/shared/notes.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_earlier_junction_wins_over_later_regular_path(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-early-junction-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        regular = out / "z" / "shared"
        regular.mkdir(parents=True)
        (regular / "notes.txt").write_bytes(b"hand written\n")
        _junction(out / "a", regular)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == ["a/notes.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction semantics")
@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_two_nested_junctions_to_one_destination_terminate_once(target: str) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="package-lane-nested-dup-", dir=ROOT / ".tmp"))
    try:
        out = scratch / "out"
        out.mkdir()
        generated = _generate(CODEC_IR, target, out, "--manifest", MANIFEST_NAME, timeout=20)
        assert generated.returncode == 0, generated.stderr
        shared = out / "mid" / "shared"
        shared.mkdir(parents=True)
        (shared / "notes.txt").write_bytes(b"hand written\n")
        (out / "a").mkdir()
        (out / "b").mkdir()
        _junction(out / "a" / "link1", shared)
        _junction(out / "b" / "link2", shared)
        verified = _verify(CODEC_IR, target, out, timeout=15)
        assert verified.returncode == 0, verified.stderr
        report = json.loads(verified.stdout)
        assert report["status"] == "fresh"
        assert report["handwritten_paths"] == ["a/link1/notes.txt"]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
