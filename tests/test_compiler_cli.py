"""Subprocess contract tests for the author-facing model CLI."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from codology.author import compiler_api
from codology.author.generate_api import GenerateError, generate_package
from codology.model.snapshot import DefinitionKey
from examples.replenishment import model as replenishment

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "examples" / "replenishment" / "model.py"
CODEC_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
SCALARS_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-ts-scalars.json"
PRODUCT = DefinitionKey("replenishment.product", "1.0.0")
_PINNED_SHA256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"

_SENTINELS: dict[str, bytes] = {
    "HANDWRITTEN.md": b"# hand written consumer notes\n",
    "Cargo.toml": b"[package]\nname = 'consumer-sentinel'\n",
    "src/handwritten.rs": b"// hand written rust code\n",
    "domain.ts": b"// hand written domain\n",
    "codec.ts": b"// hand written codec\n",
    "package.json": b'{"type": "commonjs"}\n',
    "notes/readme.txt": b"consumer notes\n",
}


def _cli(*arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "codology.author.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )


def _snapshot(root: Path) -> dict[str, bytes]:
    if not root.exists():
        return {}
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _populate_workspace(root: Path) -> dict[str, bytes]:
    for relative, content in _SENTINELS.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return _snapshot(root)


def _generate(
    ir: Path,
    target: str,
    out: Path,
    *extra: str,
    json_mode: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    arguments = ["generate", "--ir", str(ir), "--target", target, "--out", str(out), *extra]
    if json_mode:
        arguments.append("--json")
    return _cli(*arguments)


def _api_diagnostic_bytes(source: bytes, *, target: str, options: object = None) -> bytes:
    with pytest.raises(GenerateError) as raised:
        generate_package(source, target=target, options=options)  # type: ignore[arg-type]
    return raised.value.diagnostic.to_json() + b"\n"


def test_check_accepts_replenishment_model_in_subprocess() -> None:
    result = _cli("check", "--model", str(MODEL))

    assert result.returncode == 0
    assert result.stdout.strip() == b"ok"


def test_export_matches_api_and_writes_canonical_replenishment_bytes(tmp_path: Path) -> None:
    expected = compiler_api.export(
        (replenishment.REPLENISHMENT_GROUP, replenishment.PURCHASE_ORDER_GROUP),
        (PRODUCT,),
    )
    result = _cli("export", "--model", str(MODEL), "--root", "replenishment.product@1.0.0")

    assert result.returncode == 0
    assert hashlib.sha256(result.stdout).hexdigest() == _PINNED_SHA256
    assert result.stdout == expected

    output = tmp_path / "product.ir.json"
    written = _cli(
        "export",
        "--model",
        str(MODEL),
        "--root",
        "replenishment.product@1.0.0",
        "--out",
        str(output),
    )

    assert written.returncode == 0
    assert output.read_bytes() == expected


def test_broken_model_check_and_export_fail_without_touching_output(tmp_path: Path) -> None:
    model = tmp_path / "broken.py"
    model.write_text(
        "from codology.declarations import Link, Module, ObjectType\n"
        "class BrokenProduct(ObjectType):\n"
        "    identity = 'broken.product'\n"
        "    version = '1.0.0'\n"
        "    warehouse = Link['missing.warehouse', 'one', 'navigable', 'required']\n"
        "class BrokenCatalog(Module):\n"
        "    identity = 'broken.catalog'\n"
        "    version = '1.0.0'\n"
        "    exports = (BrokenProduct,)\n",
        encoding="utf-8",
    )

    checked = _cli("check", "--model", str(model))
    assert checked.returncode == 1
    assert b"unresolved-reference" in checked.stdout

    absent_output = tmp_path / "absent.ir.json"
    failed_export = _cli(
        "export",
        "--model",
        str(model),
        "--root",
        "broken.product@1.0.0",
        "--out",
        str(absent_output),
    )
    assert failed_export.returncode == 1
    assert b"unresolved-reference" in failed_export.stderr
    assert not absent_output.exists()

    existing_output = tmp_path / "existing.ir.json"
    original = b"keep these bytes unchanged"
    existing_output.write_bytes(original)
    failed_export = _cli(
        "export",
        "--model",
        str(model),
        "--root",
        "broken.product@1.0.0",
        "--out",
        str(existing_output),
    )
    assert failed_export.returncode == 1
    assert b"unresolved-reference" in failed_export.stderr
    assert existing_output.read_bytes() == original


def test_missing_or_unrecognized_model_returns_usage_failure_without_traceback(
    tmp_path: Path,
) -> None:
    missing = _cli("check", "--model", str(tmp_path / "missing.py"))
    assert missing.returncode == 2
    assert b"Traceback" not in missing.stderr

    model_without_module = tmp_path / "no_module.py"
    model_without_module.write_text("VALUE = 1\n", encoding="utf-8")
    unrecognized = _cli("check", "--model", str(model_without_module))
    assert unrecognized.returncode == 2
    assert b"Module declaration" in unrecognized.stderr
    assert b"Traceback" not in unrecognized.stderr


def test_export_rejects_malformed_root_as_usage_failure() -> None:
    result = _cli("export", "--model", str(MODEL), "--root", "not-a-root")

    assert result.returncode == 2
    assert b"Traceback" not in result.stderr


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_generate_matches_api_bytes_and_json_for_both_targets(tmp_path: Path, target: str) -> None:
    workspace = tmp_path / f"{target}-workspace"
    sentinels = _populate_workspace(workspace)
    expected = generate_package(CODEC_IR.read_bytes(), target=target)

    result = _generate(CODEC_IR, target, workspace)

    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == expected.to_json() + b"\n"
    assert json.loads(result.stdout)["package_digest"] == expected.digest
    assert _snapshot(workspace) == {**sentinels, **dict(expected.files)}
    assert not [item for item in tmp_path.iterdir() if item.name.startswith(".codology-generate-")]

    human_workspace = tmp_path / f"{target}-human"
    human = _generate(CODEC_IR, target, human_workspace, json_mode=False)

    assert human.returncode == 0
    assert expected.digest.encode() in human.stdout
    assert b"Traceback" not in human.stderr
    assert _snapshot(human_workspace) == dict(expected.files)


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_generate_options_match_api_mapping(tmp_path: Path, target: str) -> None:
    mapping = {
        "rust_ir_dependency_path": "../custom-ir",
        "include_source_ir": True,
        "package_label": "demo-label",
    }
    expected = generate_package(CODEC_IR.read_bytes(), target=target, options=mapping)
    workspace = tmp_path / target

    result = _generate(
        CODEC_IR,
        target,
        workspace,
        "--option",
        "rust_ir_dependency_path=../custom-ir",
        "--option",
        "include_source_ir=true",
        "--option",
        "package_label=demo-label",
    )

    assert result.returncode == 0
    assert result.stdout == expected.to_json() + b"\n"
    assert _snapshot(workspace) == dict(expected.files)
    assert "source-ir.json" in expected.files


@pytest.mark.parametrize(
    ("case", "arguments", "expected_code", "expected_path", "api_options"),
    [
        ("wrong_target", (), "unsupported_target", "target", None),
        (
            "unknown_option",
            ("--option", "bogus=1"),
            "unknown_option",
            "/options",
            {"bogus": 1},
        ),
        (
            "invalid_option_bool",
            ("--option", "include_source_ir=1"),
            "invalid_option",
            "options.include_source_ir",
            {"include_source_ir": 1},
        ),
        (
            "invalid_option_path",
            ("--option", "rust_ir_dependency_path=/absolute/ir"),
            "invalid_option",
            "options.rust_ir_dependency_path",
            {"rust_ir_dependency_path": "/absolute/ir"},
        ),
        ("malformed_option_syntax", ("--option", "broken"), "invalid_arguments", "options", None),
        ("empty_option_name", ("--option", "=x"), "invalid_arguments", "options", None),
    ],
    ids=[
        "wrong_target",
        "unknown_option",
        "invalid_option_bool",
        "invalid_option_path",
        "malformed_option_syntax",
        "empty_option_name",
    ],
)
def test_generate_invalid_target_and_options_leave_workspace_intact(
    tmp_path: Path,
    case: str,
    arguments: tuple[str, ...],
    expected_code: str,
    expected_path: str,
    api_options: object,
) -> None:
    del case
    raw = CODEC_IR.read_bytes()
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    target = "go" if expected_code == "unsupported_target" else "rust"

    result = _generate(CODEC_IR, target, workspace, *arguments)

    assert result.returncode == 1
    assert result.stderr == b""
    diagnostic = json.loads(result.stdout)
    assert diagnostic["code"] == expected_code
    assert diagnostic["path"] == expected_path
    assert str(tmp_path).encode() not in result.stdout
    assert _snapshot(workspace) == sentinels
    if expected_code != "invalid_arguments":
        assert result.stdout == _api_diagnostic_bytes(raw, target=target, options=api_options)


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_generate_backend_failure_is_cannot_complete_and_preserves_workspace(
    tmp_path: Path, target: str
) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    result = _generate(SCALARS_IR, target, workspace)

    assert result.returncode == 2
    assert result.stderr == b""
    diagnostic = json.loads(result.stdout)
    assert diagnostic["code"] == "generation_failed"
    assert diagnostic["stage"] == "generation"
    assert diagnostic["details"]["backend"] == target
    assert result.stdout == _api_diagnostic_bytes(SCALARS_IR.read_bytes(), target=target)
    assert _snapshot(workspace) == sentinels


def _mutate_ir(case: str, raw: bytes) -> bytes:
    if case == "malformed_json":
        return b"{"
    if case == "bad_utf8":
        return bytes((255, 254))
    if case == "wrong_version":
        return raw.replace(b"codology.ir.minimal/2", b"codology.ir.minimal/1", 1)
    if case == "broken_field":
        return raw.replace(b'"scalar"', b'"strange"', 1)
    raise AssertionError(f"unexpected case: {case}")


@pytest.mark.parametrize(
    ("case", "expected_code", "expected_path"),
    [
        ("malformed_json", "invalid_ir", ""),
        ("bad_utf8", "invalid_ir", ""),
        ("wrong_version", "unsupported_ir_version", "/irFormat"),
        ("broken_field", "invalid_ir", None),
    ],
    ids=["malformed_json", "bad_utf8", "wrong_version", "broken_field"],
)
def test_generate_invalid_ir_leave_workspace_intact(
    tmp_path: Path,
    case: str,
    expected_code: str,
    expected_path: str | None,
) -> None:
    raw = _mutate_ir(case, CODEC_IR.read_bytes())
    ir_path = tmp_path / "broken.json"
    ir_path.write_bytes(raw)
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    result = _generate(ir_path, "rust", workspace)

    assert result.returncode == 1
    assert result.stderr == b""
    diagnostic = json.loads(result.stdout)
    assert diagnostic["code"] == expected_code
    assert diagnostic["stage"] == "ir"
    if expected_path is not None:
        assert diagnostic["path"] == expected_path
    assert str(tmp_path).encode() not in result.stdout
    assert result.stdout == _api_diagnostic_bytes(raw, target="rust")
    assert _snapshot(workspace) == sentinels

    human = _generate(ir_path, "rust", workspace, json_mode=False)
    assert human.returncode == 1
    assert human.stdout == b""
    assert expected_code.encode() in human.stderr
    assert b"Traceback" not in human.stderr
    assert _snapshot(workspace) == sentinels


def test_generate_missing_ir_and_unwritable_output_are_cannot_complete(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    missing = _generate(tmp_path / "missing.json", "rust", workspace)
    assert missing.returncode == 2
    assert missing.stderr == b""
    diagnostic = json.loads(missing.stdout)
    assert diagnostic["code"] == "input_read_failed"
    assert diagnostic["path"] == "missing.json"
    assert b"Traceback" not in missing.stdout
    assert str(tmp_path).encode() not in missing.stdout
    assert _snapshot(workspace) == sentinels

    output_file = workspace / "Cargo.toml"
    blocked = _generate(CODEC_IR, "rust", output_file)
    assert blocked.returncode == 2
    assert json.loads(blocked.stdout)["code"] == "output_write_failed"
    assert _snapshot(workspace) == sentinels


def test_generate_mid_write_failure_rolls_back_previously_replaced_files(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    _populate_workspace(workspace)
    (workspace / "src/handwritten.rs").unlink()
    (workspace / "src").rmdir()
    (workspace / "src").write_bytes(b"consumer src is a file, not a directory\n")
    before = _snapshot(workspace)

    result = _generate(CODEC_IR, "rust", workspace)

    assert result.returncode == 2
    assert result.stderr == b""
    diagnostic = json.loads(result.stdout)
    assert diagnostic["code"] == "output_write_failed"
    assert str(tmp_path).encode() not in result.stdout
    assert _snapshot(workspace) == before
    assert not [item for item in tmp_path.iterdir() if item.name.startswith(".codology-generate-")]


def test_generate_json_usage_error_stays_pure_json(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    missing_target = _cli("generate", "--json", "--ir", str(CODEC_IR), "--out", str(workspace))
    assert missing_target.returncode == 2
    assert missing_target.stderr == b""
    assert json.loads(missing_target.stdout)["code"] == "usage_error"
    assert _snapshot(workspace) == sentinels

    human_usage = _cli("generate", "--ir", str(CODEC_IR), "--out", str(workspace))
    assert human_usage.returncode == 2
    assert human_usage.stdout == b""
    assert b"required" in human_usage.stderr
    assert b"Traceback" not in human_usage.stderr


def test_usage_error_templates_tokenize_quoted_values_and_unrecognized_args() -> None:
    base = ["--ir", "example.json", "--target", "rust", "--out", "output"]
    secret = "SECRET_BOOLEAN_867"
    path_secret = "F:/private/workspace/.tmp/secret-ir"

    for json_mode in (True, False):
        flags = ["--json"] if json_mode else []

        def check(expected: str, *arguments: str, is_json: bool = json_mode) -> None:
            result = _cli(*arguments)
            assert result.returncode == 2
            combined = result.stdout + result.stderr
            assert b"SECRET" not in combined
            assert secret.encode("utf-8") not in combined
            assert path_secret.encode("utf-8") not in combined
            if is_json:
                assert result.stderr == b""
                assert json.loads(result.stdout)["message"] == expected
            else:
                assert result.stdout == b""
                assert expected.encode("utf-8") in result.stderr

        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            f"--json={secret}",
        )
        check(
            "argument --json: ignored explicit argument 'absolute-path-string'",
            "generate",
            *flags,
            *base,
            f"--json={path_secret}",
        )
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            "--json=SECRET_SINGLE'QUOTE_847",
        )
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            """--json=SECRET'BOTH"QUOTE_847""",
        )
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            r"--json=SECRET\BACKSLASH_847",
        )
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            "--json=SECRET (choose from PRIVATE_847",
        )
        crafted = (
            "SECRET (choose from 'check', 'export', 'export-structural', 'generate', 'verify')"
        )
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            f"--json={crafted}",
        )
        check(
            "argument -h/--help: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            f"--help={secret}",
        )
        check(
            "unrecognized arguments: redacted-argument redacted-argument",
            "generate",
            *flags,
            *base,
            "--model",
            secret,
        )
        check(
            "unrecognized arguments: redacted-argument redacted-argument",
            "generate",
            *flags,
            *base,
            "--bogus",
            secret,
        )
        check(
            "the following arguments are required: --target",
            "generate",
            *flags,
            "--ir",
            "a",
            "--out",
            "b",
        )
        check(
            "the following arguments are required: --target",
            "generate",
            *flags,
            "--ir",
            "get",
            "--out",
            "arg",
        )

    choice = _cli(secret)
    assert choice.returncode == 2
    assert secret.encode("utf-8") not in choice.stdout + choice.stderr
    assert (
        b"invalid choice: 'redacted-argument' "
        b"(choose from 'check', 'export', 'export-structural', 'generate', 'verify')"
    ) in choice.stderr

    spoof_choice = _cli("SECRET (choose from PRIVATE_847")
    assert spoof_choice.returncode == 2
    assert b"SECRET" not in spoof_choice.stdout + spoof_choice.stderr
    assert (
        b"invalid choice: 'redacted-argument' "
        b"(choose from 'check', 'export', 'export-structural', 'generate', 'verify')"
    ) in spoof_choice.stderr

    root_error = _cli("export", "--model", "m.py", "--root", secret)
    assert root_error.returncode == 2
    assert secret.encode("utf-8") not in root_error.stdout + root_error.stderr
    assert b"root must be formatted as identity@version" in root_error.stderr


def test_usage_error_names_offending_flag_in_argv_order() -> None:
    base = ["--ir", "example.json", "--target", "rust", "--out", "output"]
    sentinels = (b"SECRET_FIRST_9341", b"SECRET_SECOND_9341")

    def check(expected: str, *arguments: str, is_json: bool = False) -> None:
        result = _cli(*arguments)
        assert result.returncode == 2
        combined = result.stdout + result.stderr
        assert not any(sentinel in combined for sentinel in sentinels)
        assert expected.encode("utf-8") in combined
        if is_json:
            assert result.stderr == b""
            assert json.loads(result.stdout)["message"] == expected
        else:
            assert result.stdout == b""

    missing = [
        ("argument --ir: expected one argument", ["--ir", "--target", "rust", "--out", "out"]),
        ("argument --target: expected one argument", ["--ir", "a", "--target", "--out", "out"]),
        ("argument --out: expected one argument", ["--ir", "a", "--target", "rust", "--out"]),
        ("argument --ir: expected one argument", ["--ir", "--target", "--out", "out"]),
        ("argument --target: expected one argument", ["--ir", "-1", "--target", "--out", "out"]),
        ("argument --target: expected one argument", ["--ir", "-1.5", "--target", "--out", "out"]),
        ("argument --target: expected one argument", ["--ir", "-", "--target", "--out", "out"]),
        (
            "argument --ir: expected one argument",
            ["--ir", "--", "--target", "rust", "--out", "out"],
        ),
        ("argument --target: expected one argument", ["--ir", "x", "--tar", "--out", "out"]),
        ("argument --target: expected one argument", ["--ir", "x", "--t", "--out", "out"]),
        (
            "argument --manifest: expected one argument",
            ["--ir", "x", "--target", "rust", "--out", "out", "--manifest"],
        ),
    ]
    for expected, rest in missing:
        for json_mode in (True, False):
            check(
                expected, "generate", *(["--json"] if json_mode else []), *rest, is_json=json_mode
            )

    for json_mode in (True, False):
        flags = ["--json"] if json_mode else []
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            "--json=SECRET_FIRST_9341",
            "--help=SECRET_SECOND_9341",
            is_json=json_mode,
        )
        check(
            "argument -h/--help: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            "--help=SECRET_FIRST_9341",
            "--json=SECRET_SECOND_9341",
            is_json=json_mode,
        )

    for json_mode in (True, False):
        flags = ["--json"] if json_mode else []
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            "--json=SECRET_FIRST_9341",
            "--help=SECRET_SECOND_9341",
            *base,
            is_json=json_mode,
        )
        check(
            "argument -h/--help: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            *base,
            "-h=SECRET_FIRST_9341",
            "--json=SECRET_SECOND_9341",
            is_json=json_mode,
        )
        check(
            "ambiguous option: redacted-argument",
            "generate",
            *flags,
            *base,
            "--o=SECRET_FIRST_9341",
            is_json=json_mode,
        )
        check(
            "unrecognized arguments: redacted-argument redacted-argument",
            "generate",
            *flags,
            *base,
            "--",
            "SECRET_FIRST_9341",
            is_json=json_mode,
        )

    check(
        "argument --model: expected one argument",
        "export",
        "--model",
        "--root",
        "domain.catalog@1.0.0",
    )


def test_required_flag_list_uses_owned_literals_only() -> None:
    def check(expected: str, *arguments: str, is_json: bool = False) -> None:
        result = _cli(*arguments)
        assert result.returncode == 2
        combined = result.stdout + result.stderr
        assert b"SECRET_SPOOF_9341" not in combined
        assert expected.encode("utf-8") in combined
        if is_json:
            assert result.stderr == b""
            assert json.loads(result.stdout)["message"] == expected
        else:
            assert result.stdout == b""

    required: list[tuple[str, list[str]]] = [
        ("the following arguments are required: --out", ["--ir", "x", "--tar", "rust"]),
        ("the following arguments are required: --out", ["--ir", "x", "--t", "rust"]),
        ("the following arguments are required: --out", ["--i", "x", "--tar", "rust"]),
        ("the following arguments are required: --out", ["--ir=x", "--tar=rust"]),
        ("the following arguments are required: --target", ["--ir", "a", "--out", "b"]),
        ("the following arguments are required: --ir, --target, --out", []),
        (
            "the following arguments are required: --target, --out",
            ["--ir", "x", "--", "--target", "rust"],
        ),
    ]
    for expected, rest in required:
        for json_mode in (True, False):
            check(
                expected, "generate", *(["--json"] if json_mode else []), *rest, is_json=json_mode
            )

    check(
        "argument --root: expected one argument",
        "export",
        "--model",
        "m.py",
        "--root",
        "--",
    )
    for json_mode in (True, False):
        flags = ["--json"] if json_mode else []
        check(
            "argument --json: ignored explicit argument 'redacted-argument'",
            "generate",
            *flags,
            "--ir",
            "x",
            "--target",
            "rust",
            "--out",
            "out",
            "--json=the following arguments are required: SECRET_SPOOF_9341",
            is_json=json_mode,
        )

    check("the following arguments are required: command")


def test_unrecognized_tail_never_echoes_owned_literal_spellings() -> None:
    base = ["--ir", "x", "--target", "rust", "--out", "out"]
    literals = ("verify", "generate", "check", "--target", "--json", "--model", "--help")
    for json_mode in (True, False):
        flags = ["--json"] if json_mode else []
        for literal in literals:
            for tail in ([literal], [f"SECRET {literal} PRIVATE"], [f"--bogus={literal}"]):
                result = _cli("generate", *flags, *base, "--", "--bogus", *tail)
                assert result.returncode == 2
                combined = result.stdout + result.stderr
                assert b"SECRET" not in combined and b"PRIVATE" not in combined
                assert b"unrecognized arguments: " in combined
                for word in (
                    "verify",
                    "generate",
                    "check",
                    "--target",
                    "--json",
                    "--model",
                    "--help",
                ):
                    assert (
                        word.encode("utf-8") not in combined.split(b"unrecognized arguments: ")[1]
                    )
                if json_mode:
                    assert result.stderr == b""
                    decoded = json.loads(result.stdout)["message"]
                    assert set(decoded.split(": ", 1)[1].split()) <= {
                        "redacted-argument",
                        "absolute-path-string",
                    }


def test_unrecognized_extras_preserve_exact_argv_element_counts() -> None:
    base = ["--ir", "x", "--target", "rust", "--out", "out"]
    cases = [
        (["--bogus", "A B"], 2),
        (["--bogus", "A", "B"], 3),
        (["--bogus", ""], 2),
        (["--bogus", "SECRET --model verify"], 2),
        (["--bogus", "--model"], 2),
        (["--model=SECRET_CROSS_EQ_9F3A"], 1),
        (["--", "-1", "A B"], 3),
    ]
    for tail, count in cases:
        for json_mode in (True, False):
            args = ["generate", *(["--json"] if json_mode else []), *base, *tail]
            result = _cli(*args)
            assert result.returncode == 2
            combined = result.stdout + result.stderr
            assert (
                b"SECRET" not in combined
                and b"--model" not in combined.split(b"unrecognized arguments: ")[1]
            )
            message = (
                json.loads(result.stdout)["message"]
                if json_mode
                else combined.decode("utf-8").splitlines()[-1]
            )
            tokens = message.split("unrecognized arguments: ", 1)[1].split()
            assert len(tokens) == count
            assert set(tokens) <= {"redacted-argument", "absolute-path-string"}
