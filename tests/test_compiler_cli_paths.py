"""Subprocess path-privacy contract tests for the author-facing model CLI."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import json
from pathlib import Path

import pytest

from codology.author.generate_api import GenerateError, generate_package
from tests.test_compiler_cli import CODEC_IR, _cli, _generate, _populate_workspace, _snapshot


@pytest.mark.parametrize(
    "absolute",
    [
        "/private/workspace/.tmp/secret-ir",
        "F:/private/workspace/.tmp/secret-ir",
        "C:\\private\\workspace\\.tmp\\secret-ir",
        "prefix/F:/private/workspace/.tmp/secret-ir",
        "/秘密/文書",
        "prefix/F:/秘密/文書",
        "/ private/customer",
        "../../notes;/private/customer",
    ],
    ids=[
        "posix",
        "drive-forward",
        "drive-backslash",
        "embedded-drive",
        "unicode-posix",
        "unicode-embedded",
        "space-leading-segment",
        "embedded-after-relative",
    ],
)
def test_generate_absolute_path_option_never_leaks_value(tmp_path: Path, absolute: str) -> None:
    raw = CODEC_IR.read_bytes()
    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target="rust", options={"rust_ir_dependency_path": absolute})
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "invalid_option"
    assert diagnostic.path == "options.rust_ir_dependency_path"
    assert diagnostic.details["actual"] == "absolute-path-string"
    assert absolute.encode() not in diagnostic.to_json()

    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    argument = f"rust_ir_dependency_path={absolute}"

    machine = _generate(CODEC_IR, "rust", workspace, "--option", argument)
    assert machine.returncode == 1
    assert machine.stderr == b""
    assert machine.stdout == diagnostic.to_json() + b"\n"
    assert absolute.encode() not in machine.stdout
    assert _snapshot(workspace) == sentinels

    human = _generate(CODEC_IR, "rust", workspace, "--option", argument, json_mode=False)
    assert human.returncode == 1
    assert human.stdout == b""
    assert b"invalid_option" in human.stderr
    assert absolute.encode() not in human.stderr
    assert _snapshot(workspace) == sentinels


@pytest.mark.parametrize(
    ("bad_target", "expected_actual"),
    [
        ("/private/workspace/.tmp/secret-ir", "absolute-path-string"),
        ("F:/private/workspace/.tmp/secret-ir", "absolute-path-string"),
        ("C:\\private\\workspace\\.tmp\\secret-ir", "absolute-path-string"),
        ("\\\\server\\share\\secret-ir", "absolute-path-string"),
        ("prefix/F:/private/workspace/.tmp/secret-ir", "absolute-path-string"),
        ("/秘密/文書", "absolute-path-string"),
        ("prefix/F:/秘密/文書", "absolute-path-string"),
        ("/ private/customer", "absolute-path-string"),
        ("../../notes;/private/customer", "absolute-path-string"),
        ("go", "str"),
        ("", "str"),
        ("Rust", "str"),
    ],
    ids=[
        "posix",
        "drive-forward",
        "drive-backslash",
        "unc",
        "embedded-drive",
        "unicode-posix",
        "unicode-embedded",
        "space-leading-segment",
        "embedded-after-relative",
        "other",
        "empty",
        "case",
    ],
)
def test_generate_rejected_target_never_leaks_value(
    tmp_path: Path, bad_target: str, expected_actual: str
) -> None:
    raw = CODEC_IR.read_bytes()
    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target=bad_target)
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "unsupported_target"
    assert diagnostic.path == "target"
    assert diagnostic.stage == "input"
    assert diagnostic.details["actual"] == expected_actual
    if bad_target:
        assert bad_target.encode() not in diagnostic.to_json()

    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    machine = _generate(CODEC_IR, bad_target, workspace)
    assert machine.returncode == 1
    assert machine.stderr == b""
    assert machine.stdout == diagnostic.to_json() + b"\n"
    if bad_target:
        assert bad_target.encode() not in machine.stdout
    assert _snapshot(workspace) == sentinels

    human = _generate(CODEC_IR, bad_target, workspace, json_mode=False)
    assert human.returncode == 1
    assert human.stdout == b""
    assert b"unsupported_target" in human.stderr
    if bad_target:
        assert bad_target.encode() not in human.stderr
    assert _snapshot(workspace) == sentinels


def test_generate_unknown_flag_usage_error_scrubs_absolute_path(tmp_path: Path) -> None:
    target_path = "F:/private/workspace/.tmp/secret-ir"
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    machine = _cli(
        "generate",
        "--json",
        "--ir",
        str(CODEC_IR),
        "--target",
        "rust",
        "--out",
        str(workspace),
        "--unknown",
        target_path,
    )
    assert machine.returncode == 2
    assert machine.stderr == b""
    usage = json.loads(machine.stdout)
    assert usage["code"] == "usage_error"
    assert usage["path"] == "arguments"
    assert target_path.encode() not in machine.stdout
    assert _snapshot(workspace) == sentinels

    human = _cli(
        "generate",
        "--ir",
        str(CODEC_IR),
        "--target",
        "rust",
        "--out",
        str(workspace),
        "--unknown",
        target_path,
    )
    assert human.returncode == 2
    assert human.stdout == b""
    assert target_path.encode() not in human.stderr
    assert _snapshot(workspace) == sentinels


@pytest.mark.parametrize(
    "option_key",
    [
        "F:/private/workspace/.tmp/secret-ir",
        "C:\\private\\workspace\\.tmp\\secret-ir",
        "/private/workspace/.tmp/secret-ir",
        "\\\\server\\share\\secret-ir",
        "prefix/F:/private/workspace/.tmp/secret-ir",
        "/秘密/文書",
        "/秘密/private/doc",
        "F:/秘密/文書",
        "/ private/customer",
        "../../notes;/private/customer",
        "../../notes;/ private/customer",
    ],
    ids=[
        "drive-forward",
        "drive-backslash",
        "posix",
        "unc",
        "embedded-drive",
        "unicode-posix",
        "unicode-mixed",
        "unicode-drive",
        "space-leading-segment",
        "embedded-after-relative",
        "embedded-space-after-relative",
    ],
)
def test_generate_path_shaped_unknown_option_key_never_leaks_value(
    tmp_path: Path, option_key: str
) -> None:
    raw = CODEC_IR.read_bytes()
    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target="rust", options={option_key: 1})
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "unknown_option"
    assert diagnostic.path == "options.absolute-path-string"
    assert diagnostic.stage == "options"
    assert diagnostic.message == "unknown generate option: absolute-path-string"
    assert diagnostic.details["unknown_options"] == ["absolute-path-string"]
    assert option_key.encode() not in diagnostic.to_json()

    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    argument = f"{option_key}=1"

    machine = _generate(CODEC_IR, "rust", workspace, "--option", argument)
    assert machine.returncode == 1
    assert machine.stderr == b""
    assert machine.stdout == diagnostic.to_json() + b"\n"
    assert option_key.encode() not in machine.stdout
    assert _snapshot(workspace) == sentinels

    human = _generate(CODEC_IR, "rust", workspace, "--option", argument, json_mode=False)
    assert human.returncode == 1
    assert human.stdout == b""
    assert b"unknown_option" in human.stderr
    assert option_key.encode() not in human.stderr
    assert _snapshot(workspace) == sentinels


@pytest.mark.parametrize(
    ("flag", "path_marker"),
    [
        (
            "--unknown/F:/private/workspace/.tmp/secret-ir",
            "F:/private/workspace/.tmp/secret-ir",
        ),
        (
            "--unknown=C:\\private\\workspace\\.tmp\\secret-ir",
            "C:\\private\\workspace\\.tmp\\secret-ir",
        ),
        ("--unknown=/private/workspace/.tmp/secret-ir", "/private/workspace/.tmp/secret-ir"),
        ("--unknown\\\\server\\share\\secret-ir", "\\\\server\\share\\secret-ir"),
        ("--unknown=/秘密/文書", "/秘密/文書"),
        ("--unknown/秘密/文書", "/秘密/文書"),
        ("--unknown//秘密/文書", "/秘密/文書"),
        ("--unknown=/ private", "/ private"),
        ("--unknown=/ private/customer", "/ private/customer"),
        ("--unknown// private/customer", "/ private/customer"),
        ("--unknown=../../notes;/private/customer", "../../notes;/private/customer"),
    ],
    ids=[
        "embedded-drive-after-slash",
        "drive-after-equals",
        "posix-after-equals",
        "unc-after-slash",
        "unicode-after-equals",
        "unicode-embedded",
        "unicode-double-slash",
        "space-leading-single-after-equals",
        "space-leading-after-equals",
        "space-leading-double-slash",
        "embedded-after-relative",
    ],
)
def test_generate_embedded_path_in_unknown_flag_never_leaks(
    tmp_path: Path, flag: str, path_marker: str
) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    base = ["--ir", str(CODEC_IR), "--target", "rust", "--out", str(workspace), flag]

    machine = _cli("generate", "--json", *base)
    assert machine.returncode == 2
    assert machine.stderr == b""
    usage = json.loads(machine.stdout.decode("utf-8"))
    assert usage["code"] == "usage_error"
    assert usage["path"] == "arguments"
    assert usage["message"].endswith("absolute-path-string")
    assert path_marker not in json.dumps(usage, ensure_ascii=False)
    assert _snapshot(workspace) == sentinels

    human = _cli("generate", *base)
    assert human.returncode == 2
    assert human.stdout == b""
    assert b"absolute-path-string" in human.stderr
    assert path_marker.encode("utf-8") not in human.stderr
    assert b"Traceback" not in human.stderr
    assert _snapshot(workspace) == sentinels

    ordinary = _cli("generate", "--json", *base[:-1], "--bogus")
    assert ordinary.returncode == 2
    assert json.loads(ordinary.stdout)["message"] == "unrecognized arguments: --bogus"


@pytest.mark.parametrize(
    ("argument", "leak_marker"),
    [
        ("/private/customer", "/private/customer"),
        ("/ private", "/ private"),
        ("/ private/customer", "/ private/customer"),
        ("/ private/customer/orders", "/ private/customer"),
        ("F:/abs/path", "F:/abs/path"),
        ("/秘密/文書", "/秘密/文書"),
        ("/ 秘密/文書", "/ 秘密/文書"),
        ("../../notes;/private/customer", "../../notes;/private/customer"),
        ("../../ir", None),
        ("foo/bar", None),
    ],
    ids=[
        "posix",
        "space-leading-single",
        "space-leading",
        "space-leading-multi",
        "drive",
        "unicode",
        "unicode-space-leading",
        "embedded-after-relative",
        "relative",
        "ordinary",
    ],
)
def test_generate_unknown_flag_followed_by_path_argument_never_leaks(
    tmp_path: Path, argument: str, leak_marker: str | None
) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    base = ["--ir", str(CODEC_IR), "--target", "rust", "--out", str(workspace)]

    machine = _cli("generate", "--json", *base, "--bogus", argument)
    assert machine.returncode == 2
    assert machine.stderr == b""
    usage = json.loads(machine.stdout.decode("utf-8"))
    assert usage["code"] == "usage_error"
    assert usage["path"] == "arguments"
    decoded = json.dumps(usage, ensure_ascii=False)
    if leak_marker is None:
        assert usage["message"] == f"unrecognized arguments: --bogus {argument}"
    else:
        assert leak_marker not in decoded
        assert "absolute-path-string" in decoded
    assert _snapshot(workspace) == sentinels

    human = _cli("generate", *base, "--bogus", argument)
    assert human.returncode == 2
    assert human.stdout == b""
    assert b"Traceback" not in human.stderr
    if leak_marker is None:
        assert argument.encode("utf-8") in human.stderr
    else:
        assert leak_marker.encode("utf-8") not in human.stderr
        assert b"absolute-path-string" in human.stderr
    assert _snapshot(workspace) == sentinels


def test_generate_punctuation_leading_root_paths_are_scrubbed(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    base = ["--ir", str(CODEC_IR), "--target", "rust", "--out", str(workspace)]
    paths = (
        "/=private",
        "/-private",
        "/_private",
        "/.private",
        "/+private",
        "/@private",
        "/%private",
        "/(private",
        "/~private",
    )
    for path in paths:
        for extra in (
            ["--bogus", path],
            [f"--unknown={path}"],
            ["--option", f"{path}=1"],
            ["--option", f"rust_ir_dependency_path={path}"],
        ):
            machine = _cli("generate", "--json", *base, *extra)
            assert machine.returncode in (1, 2)
            assert machine.stderr == b""
            assert path.encode("utf-8") not in machine.stdout
            human = _cli("generate", *base, *extra)
            assert human.returncode == machine.returncode
            assert path.encode("utf-8") not in human.stderr
        assert _snapshot(workspace) == sentinels
