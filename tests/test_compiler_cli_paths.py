"""Subprocess path-privacy contract tests for the author-facing model CLI."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import json
from pathlib import Path

import pytest

from codology.author.generate_api import GenerateError, generate_package
from tests.test_compiler_cli import (
    CODEC_IR,
    SCALARS_IR,
    _cli,
    _generate,
    _populate_workspace,
    _snapshot,
)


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
    assert diagnostic.path == "/options"
    assert diagnostic.stage == "options"
    assert diagnostic.message == "unknown generate option: redacted-option"
    assert diagnostic.details["unknown_options"] == ["redacted-option"]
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
    assert json.loads(ordinary.stdout)["message"] == "unrecognized arguments: redacted-argument"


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
        assert usage["message"] == "unrecognized arguments: redacted-argument redacted-argument"
    else:
        assert leak_marker not in decoded
        assert "absolute-path-string" in decoded
    assert _snapshot(workspace) == sentinels

    human = _cli("generate", *base, "--bogus", argument)
    assert human.returncode == 2
    assert human.stdout == b""
    assert b"Traceback" not in human.stderr
    assert argument.encode("utf-8") not in human.stderr
    if leak_marker is None:
        assert b"redacted-argument" in human.stderr
    else:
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


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_reader_error_context_never_crosses_api_or_cli_diagnostic_boundary(
    tmp_path: Path, target: str
) -> None:
    base = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    sentinels = (
        "/private/customer",
        "SECRET_IDENTITY_9F3A",
        "SECRET_OWNER_9F3A",
        "SECRET_FIELD_9F3A",
    )
    bad_kind = copy.deepcopy(base)
    bad_kind["objectTypes"][0]["identity"] = sentinels[1]
    bad_kind["objectTypes"][0]["owner"]["identity"] = sentinels[2]
    bad_kind["objectTypes"][0]["fields"][0]["type"] = {
        "kind": sentinels[0],
        "fields": [],
    }

    duplicate = copy.deepcopy(base)
    duplicate["objectTypes"][0]["identity"] = sentinels[1]
    duplicate["objectTypes"][0]["owner"]["identity"] = sentinels[2]
    duplicate["objectTypes"][0]["fields"][0]["name"] = sentinels[3]
    duplicate["objectTypes"][0]["fields"].append(
        copy.deepcopy(duplicate["objectTypes"][0]["fields"][0])
    )

    workspace = tmp_path / "workspace"
    sentinels_map = _populate_workspace(workspace)
    for case, expected_path in (
        (bad_kind, "/objectTypes/0/fields/0/type/kind"),
        (duplicate, f"/objectTypes/0/fields/{len(duplicate['objectTypes'][0]['fields']) - 1}/name"),
    ):
        raw = json.dumps(case).encode("utf-8")
        with pytest.raises(GenerateError) as raised:
            generate_package(raw, target=target)
        diagnostic = raised.value.diagnostic
        assert diagnostic.code == "invalid_ir"
        assert diagnostic.path == expected_path
        assert diagnostic.details["reader_code"] == "invalid_document"
        assert diagnostic.details["actual"] == "str"
        api_json = diagnostic.to_json().decode("utf-8")
        for marker in sentinels:
            assert marker not in api_json

        ir_path = tmp_path / "broken.json"
        ir_path.write_bytes(raw)
        machine = _generate(ir_path, target, workspace)
        assert machine.returncode == 1
        assert machine.stderr == b""
        decoded = json.loads(machine.stdout)
        assert decoded["code"] == "invalid_ir"
        assert decoded["path"] == expected_path
        assert decoded["details"]["reader_code"] == "invalid_document"
        for marker in sentinels:
            assert marker.encode("utf-8") not in machine.stdout

        human = _generate(ir_path, target, workspace, json_mode=False)
        assert human.returncode == 1
        assert human.stdout == b""
        assert b"invalid_ir" in human.stderr
        assert expected_path.encode("utf-8") in human.stderr
        for marker in sentinels:
            assert marker.encode("utf-8") not in human.stderr
        assert _snapshot(workspace) == sentinels_map


def test_ordinary_secret_option_keys_and_usage_arguments_are_redacted(tmp_path: Path) -> None:
    option_secret = "SECRET_OPTION_KEY_9F3A"
    argument_secret = "SECRET_FLAG_ARG_9F3A"
    raw = CODEC_IR.read_bytes()
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)

    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target="rust", options={option_secret: 1})
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "unknown_option"
    assert diagnostic.path == "/options"
    assert diagnostic.message == "unknown generate option: redacted-option"
    assert diagnostic.details["unknown_options"] == ["redacted-option"]
    assert option_secret.encode("utf-8") not in diagnostic.to_json()

    machine = _generate(CODEC_IR, "rust", workspace, "--option", f"{option_secret}=1")
    assert machine.returncode == 1
    assert machine.stderr == b""
    assert machine.stdout == diagnostic.to_json() + b"\n"
    human = _generate(
        CODEC_IR, "rust", workspace, "--option", f"{option_secret}=1", json_mode=False
    )
    assert human.returncode == 1
    assert human.stdout == b""
    assert b"unknown_option" in human.stderr
    assert option_secret.encode("utf-8") not in human.stderr

    base = ["--ir", str(CODEC_IR), "--target", "rust", "--out", str(workspace)]
    usage = _cli("generate", "--json", *base, "--bogus", argument_secret)
    assert usage.returncode == 2
    assert usage.stderr == b""
    decoded = json.loads(usage.stdout)
    assert decoded["code"] == "usage_error"
    assert decoded["path"] == "arguments"
    assert decoded["message"] == "unrecognized arguments: redacted-argument redacted-argument"
    assert argument_secret.encode("utf-8") not in usage.stdout

    human_usage = _cli("generate", *base, "--bogus", argument_secret)
    assert human_usage.returncode == 2
    assert human_usage.stdout == b""
    assert argument_secret.encode("utf-8") not in human_usage.stderr
    assert b"redacted-argument" in human_usage.stderr

    prose = _cli("generate", "--json", "--ir", str(CODEC_IR), "--out", str(workspace))
    assert prose.returncode == 2
    assert json.loads(prose.stdout)["message"] == "the following arguments are required: --target"
    assert _snapshot(workspace) == sentinels


@pytest.mark.parametrize("command", ["check", "export", "export-structural"])
def test_legacy_cli_model_load_errors_never_leak_absolute_paths(
    tmp_path: Path, command: str
) -> None:
    secret_dir = tmp_path / "SECRET_DIR_9F3A"
    missing = secret_dir / "missing-model.py"
    arguments = [command, "--model", str(missing)]
    if command != "check":
        arguments += ["--root", "domain.catalog@1.0.0"]
    missing_result = _cli(*arguments)
    assert missing_result.returncode == 2
    missing_output = missing_result.stdout + missing_result.stderr
    assert b"model file does not exist" in missing_output
    assert b"absolute-path-string" in missing_output
    assert str(missing).encode("utf-8") not in missing_output
    assert str(tmp_path).encode("utf-8") not in missing_output
    assert b"SECRET_DIR_9F3A" not in missing_output

    failing = secret_dir / "failing-model.py"
    failing.parent.mkdir(parents=True, exist_ok=True)
    failing.write_text(
        f"raise RuntimeError({repr(str(failing) + ' SECRET_IMPORT_BODY_9F3A')})\n",
        encoding="utf-8",
    )
    fail_arguments = [command, "--model", str(failing)]
    if command != "check":
        fail_arguments += ["--root", "domain.catalog@1.0.0"]
    fail_result = _cli(*fail_arguments)
    assert fail_result.returncode == 2
    failing_output = fail_result.stdout + fail_result.stderr
    assert b"could not import model" in failing_output
    assert b"RuntimeError" in failing_output
    assert b"absolute-path-string" in failing_output
    assert str(failing).encode("utf-8") not in failing_output
    assert str(tmp_path).encode("utf-8") not in failing_output
    assert b"SECRET_DIR_9F3A" not in failing_output
    assert b"SECRET_IMPORT_BODY_9F3A" not in failing_output


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_backend_generation_errors_never_echo_sensitive_names_in_free_text(
    tmp_path: Path, target: str
) -> None:
    scalar_secrets = ("secret_customer_ratio_9f3a", "secret_customer_digest_9f3a")
    cyclic_secret = "secret_customer_next_9f3a"
    naming_secret = "9F3A_SECRET_CUSTOMER"

    scalars = json.loads(SCALARS_IR.read_text(encoding="utf-8"))
    for field in scalars["objectTypes"][0]["fields"]:
        if field["name"] == "ratio":
            field["name"] = scalar_secrets[0]
        elif field["name"] == "digest":
            field["name"] = scalar_secrets[1]

    cyclic = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    for value in cyclic["values"]:
        if value["identity"] == "domain.tree_node":
            value["fields"][1]["name"] = cyclic_secret
    cyclic["objectTypes"][0]["fields"].append(
        {
            "name": "secret_root_9f3a",
            "required": False,
            "nullable": False,
            "type": {
                "kind": "valueRef",
                "target": {"identity": "domain.tree_node", "version": "1.0.0"},
            },
        }
    )

    naming = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    naming["objectTypes"][0]["fields"][0]["name"] = naming_secret

    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    for case, expected_code, secrets in (
        (scalars, "unsupported_scalar", scalar_secrets),
        (cyclic, "cyclic_value_ref", (cyclic_secret,)),
        (naming, "invalid_member_name", (naming_secret,)),
    ):
        if case is cyclic and target == "rust":
            continue
        raw = json.dumps(case).encode("utf-8")
        with pytest.raises(GenerateError) as raised:
            generate_package(raw, target=target)
        diagnostic = raised.value.diagnostic
        assert diagnostic.code == "generation_failed"
        assert diagnostic.stage == "generation"
        assert diagnostic.details["backend"] == target
        assert diagnostic.details["backend_code"] == expected_code
        for secret in secrets:
            assert secret not in diagnostic.message
            assert secret not in json.dumps(diagnostic.details)
        # Contract intentionally updated: backend codec error paths are real
        # source-order JSON Pointers into the input IR, never IR scalar values.
        for secret in secrets:
            assert secret not in str(raised.value)
            assert secret not in diagnostic.to_json().decode("utf-8")
        if expected_code == "invalid_member_name":
            assert diagnostic.path is None
        else:
            assert diagnostic.path is not None and diagnostic.path.startswith("/")
            assert all(secret not in diagnostic.path for secret in secrets)
            node = case
            for segment in diagnostic.path[1:].split("/"):
                node = node[int(segment)] if segment.isdigit() else node[segment]
            assert node["name"] in secrets

        ir_path = tmp_path / "checked.json"
        ir_path.write_bytes(raw)
        machine = _generate(ir_path, target, workspace)
        assert machine.returncode == 2
        assert machine.stderr == b""
        decoded = json.loads(machine.stdout)
        assert decoded["code"] == "generation_failed"
        assert decoded["details"]["backend_code"] == expected_code
        for secret in secrets:
            assert secret not in decoded["message"]
            assert secret not in json.dumps(decoded["details"])
            assert secret.encode("utf-8") not in machine.stdout
        assert _snapshot(workspace) == sentinels

        human = _generate(ir_path, target, workspace, json_mode=False)
        assert human.returncode == 2
        assert human.stdout == b""
        free_text = human.stderr.split(b": ", 1)[-1]
        free_text = free_text.split(b": ", 1)[-1]
        for secret in secrets:
            assert secret.encode("utf-8") not in free_text
        assert _snapshot(workspace) == sentinels


def test_usage_scrubber_classifies_each_argv_element_independently() -> None:
    cross_secret = "SECRET_CROSS_COMMAND_9F3A"
    own_value_secret = "SECRET_MANIFEST_VALUE_9F3A"
    base = ["--ir", "example.json", "--target", "rust", "--out", "output"]

    for json_mode in (True, False):
        arguments = [
            "generate",
            *(["--json"] if json_mode else []),
            *base,
            "--manifest",
            own_value_secret,
            "--model",
            cross_secret,
        ]
        result = _cli(*arguments)
        assert result.returncode == 2
        combined = result.stdout + result.stderr
        assert cross_secret.encode("utf-8") not in combined
        assert own_value_secret.encode("utf-8") not in combined
        if json_mode:
            assert result.stderr == b""
            usage = json.loads(result.stdout)
            assert usage["code"] == "usage_error"
            assert usage["path"] == "arguments"
            assert usage["message"] == "unrecognized arguments: redacted-argument redacted-argument"
        else:
            assert result.stdout == b""
            assert b"unrecognized arguments: redacted-argument redacted-argument" in result.stderr

    prose_json = _cli(
        "generate",
        "--json",
        "--ir",
        "example.json",
        "--out",
        "output",
        "--manifest",
        own_value_secret,
    )
    assert prose_json.returncode == 2
    assert (
        json.loads(prose_json.stdout)["message"] == "the following arguments are required: --target"
    )

    prose_human = _cli(
        "generate",
        "--ir",
        "example.json",
        "--out",
        "output",
        "--manifest",
        own_value_secret,
    )
    assert prose_human.returncode == 2
    assert b"the following arguments are required: --target" in prose_human.stderr
    assert own_value_secret.encode("utf-8") not in prose_human.stderr

    flag_next = _cli("generate", "--json", *base, "--bogus", "--model")
    assert flag_next.returncode == 2
    assert json.loads(flag_next.stdout)["message"] == (
        "unrecognized arguments: redacted-argument redacted-argument"
    )

    for json_mode in (True, False):
        embedded = [
            "generate",
            *(["--json"] if json_mode else []),
            *base,
            "--model=SECRET_CROSS_EQ_9F3A",
        ]
        result = _cli(*embedded)
        assert result.returncode == 2
        combined = result.stdout + result.stderr
        assert b"SECRET_CROSS_EQ_9F3A" not in combined
        expected = "unrecognized arguments: redacted-argument"
        if json_mode:
            assert result.stderr == b""
            assert json.loads(result.stdout)["message"] == expected
        else:
            assert result.stdout == b""
            assert expected.encode("utf-8") in result.stderr

        standalone = [
            "generate",
            *(["--json"] if json_mode else []),
            *base,
            "--bogus",
            "SECRET_STANDALONE_9F3A",
        ]
        result = _cli(*standalone)
        assert result.returncode == 2
        combined = result.stdout + result.stderr
        assert b"SECRET_STANDALONE_9F3A" not in combined
        expected = "unrecognized arguments: redacted-argument redacted-argument"
        if json_mode:
            assert result.stderr == b""
            assert json.loads(result.stdout)["message"] == expected
        else:
            assert result.stdout == b""
            assert expected.encode("utf-8") in result.stderr


def test_usage_short_values_never_corrupt_fixed_argparse_prose() -> None:
    for short_a, short_b in (("a", "b"), ("get", "arg"), ("required", "r")):
        for json_mode in (True, False):
            result = _cli(
                "generate",
                *(["--json"] if json_mode else []),
                "--ir",
                short_a,
                "--out",
                short_b,
            )
            assert result.returncode == 2
            if json_mode:
                assert result.stderr == b""
                assert (
                    json.loads(result.stdout)["message"]
                    == "the following arguments are required: --target"
                )
            else:
                assert result.stdout == b""
                assert b"the following arguments are required: --target" in result.stderr

    short_tail = ("a", "b", "get", "required", "r")
    for json_mode in (True, False):
        result = _cli(
            "generate",
            *(["--json"] if json_mode else []),
            "--ir",
            "a",
            "--target",
            "rust",
            "--out",
            "b",
            "--bogus",
            *short_tail,
        )
        assert result.returncode == 2
        expected = "unrecognized arguments: " + " ".join(
            ["redacted-argument"] * (len(short_tail) + 1)
        )
        if json_mode:
            assert result.stderr == b""
            assert json.loads(result.stdout)["message"] == expected
        else:
            assert result.stdout == b""
            assert expected.encode("utf-8") in result.stderr
