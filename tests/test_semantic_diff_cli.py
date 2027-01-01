"""Subprocess contract tests for the canonical semantic diff CLI."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import pytest

from codology.evolution import (
    DeclaredRevision,
    DiagnosticKind,
    DiffStatus,
    ExternalConsumerState,
    diff_ir,
)
from codology.evolution import cli as diff_cli

ROOT = Path(__file__).resolve().parents[1]


def _ir(*, field_type: str = "string") -> dict[str, object]:
    return {
        "irFormat": "codology.ir.minimal/2",
        "modules": [],
        "objectTypes": [
            {
                "identity": "demo.item",
                "version": "1.0.0",
                "kind": "ObjectType",
                "owner": {"identity": "demo.core", "version": "1.0.0"},
                "exported": True,
                "fields": [
                    {
                        "name": "code",
                        "type": {"kind": "scalar", "name": field_type},
                    }
                ],
            }
        ],
        "extensions": {
            "org.codology.behavior/1": {
                "format": "org.codology.behavior/1",
                "functions": [],
                "actions": [],
                "effects": [],
                "behaviorExports": [],
            }
        },
    }


def _write_ir(path: Path, document: object) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _cli(*arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "codology.evolution.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )


def _diff_args(
    before: Path,
    after: Path,
    *extra: str,
    before_revision: str | None = "v1",
    after_revision: str | None = "v2",
) -> list[str]:
    arguments = ["diff", "--before-ir", str(before), "--after-ir", str(after)]
    if before_revision is not None:
        arguments += ["--before-revision", before_revision]
    if after_revision is not None:
        arguments += ["--after-revision", after_revision]
    return [*arguments, *extra]


def _machine(stdout: bytes) -> dict[str, object]:
    return cast(dict[str, object], json.loads(stdout.decode("utf-8")))


def _diagnostics(payload: dict[str, object]) -> list[dict[str, object]]:
    report = cast(dict[str, object], payload["report"])
    return cast(list[dict[str, object]], report["diagnostics"])


@pytest.mark.parametrize(
    ("after_document", "expected_status", "expected_exit"),
    [
        (None, DiffStatus.UNCHANGED, 0),
        (_ir(field_type="int64"), DiffStatus.CHANGED, 1),
        ({"irFormat": "codology.ir.minimal/2", "modules": []}, DiffStatus.NOT_EVALUATED, 2),
    ],
)
def test_cli_json_matches_api_and_exit_codes_distinguish_outcomes(
    tmp_path: Path,
    after_document: dict[str, object] | None,
    expected_status: DiffStatus,
    expected_exit: int,
) -> None:
    before_doc = _ir()
    after_doc = before_doc if after_document is None else after_document
    before = _write_ir(tmp_path / "before.json", before_doc)
    after = _write_ir(tmp_path / "after.json", after_doc)
    expected = diff_ir(
        DeclaredRevision("v1", before_doc),
        DeclaredRevision("v2", after_doc),
    )

    result = _cli(*_diff_args(before, after, "--json"))

    assert result.returncode == expected_exit
    assert expected.status is expected_status
    assert result.stdout == expected.canonical_bytes() + b"\n"
    assert _machine(result.stdout) == expected.to_dict()
    assert result.stderr == b""
    assert expected_exit != diff_cli.EXIT_POLICY_BLOCKED


def test_human_output_and_json_render_same_result_logic(tmp_path: Path) -> None:
    before = _write_ir(tmp_path / "before.json", _ir())
    after = _write_ir(tmp_path / "after.json", _ir(field_type="int64"))
    api = diff_ir(
        DeclaredRevision("v1", _ir()),
        DeclaredRevision("v2", _ir(field_type="int64")),
    )

    human = _cli(*_diff_args(before, after))
    machine = _cli(*_diff_args(before, after, "--json"))

    assert human.returncode == 1
    assert machine.returncode == 1
    text = human.stdout.decode("utf-8")
    assert text.startswith(f"status: {api.status.value} (")
    assert "beforeRevision=v1 afterRevision=v2" in text
    assert "pairedKeys=1" in text
    report = cast(dict[str, object], api.to_dict()["report"])
    structural = sum(
        1
        for item in cast(list[dict[str, object]], report["diagnostics"])
        if item["diagnosticKind"] == DiagnosticKind.STRUCTURAL_DELTA.value
    )
    assert f"structural_delta={structural}" in text
    assert human.stderr == b""
    assert _machine(machine.stdout) == api.to_dict()


@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("mode", ["missing", "invalid_json", "non_object"])
def test_missing_or_invalid_ir_is_not_evaluated_without_success_default(
    tmp_path: Path, side: str, mode: str
) -> None:
    valid = _write_ir(tmp_path / "valid.json", _ir())
    bad = tmp_path / f"{side}.json"
    if mode == "missing":
        pass
    elif mode == "invalid_json":
        bad.write_text("{not json", encoding="utf-8")
    else:
        _write_ir(bad, ["not", "an", "object"])
    before = bad if side == "before" else valid
    after = valid if side == "before" else bad

    machine = _cli(*_diff_args(before, after, "--json"))
    human = _cli(*_diff_args(before, after))

    assert machine.returncode == 2
    assert human.returncode == 2
    payload = _machine(machine.stdout)
    assert payload["status"] == DiffStatus.NOT_EVALUATED.value
    assert cast(dict[str, object], payload["report"])["status"] == "not_evaluated"
    diagnostics = _diagnostics(payload)
    assert any(
        item["diagnosticKind"] == DiagnosticKind.NOT_EVALUATED.value
        and item["declaredBeforeRevision"] == "v1"
        and item["declaredAfterRevision"] == "v2"
        and f"{side} IR" in str(item["reason"])
        for item in diagnostics
    )
    assert b"Traceback" not in machine.stderr
    assert human.stdout == b""
    assert f"{side} IR" in human.stderr.decode("utf-8")


def test_missing_declared_revisions_are_not_evaluated(tmp_path: Path) -> None:
    before = _write_ir(tmp_path / "before.json", _ir())
    after = _write_ir(tmp_path / "after.json", _ir())

    result = _cli(*_diff_args(before, after, "--json", before_revision=None))

    assert result.returncode == 2
    expected = diff_ir(_ir(), _ir(), before_revision=None, after_revision="v2")
    assert _machine(result.stdout) == expected.to_dict()
    assert any(
        item["diagnosticKind"] == DiagnosticKind.NOT_EVALUATED.value
        for item in _diagnostics(_machine(result.stdout))
    )


def test_usage_error_in_json_mode_emits_canonical_not_evaluated(tmp_path: Path) -> None:
    valid = _write_ir(tmp_path / "valid.json", _ir())

    result = _cli("diff", "--before-ir", str(valid), "--json")

    assert result.returncode == 2
    assert b"Traceback" not in result.stderr
    payload = _machine(result.stdout)
    assert payload["status"] == DiffStatus.NOT_EVALUATED.value
    assert any(
        item["diagnosticKind"] == DiagnosticKind.NOT_EVALUATED.value
        for item in _diagnostics(payload)
    )


def test_external_consumer_state_reaches_api_result(tmp_path: Path) -> None:
    before = _write_ir(tmp_path / "before.json", _ir())
    after = _write_ir(tmp_path / "after.json", _ir(field_type="int64"))
    extra: Sequence[str] = ("--external-consumer-state", "verified_empty")

    result = _cli(*_diff_args(before, after, "--json", *extra))
    expected = diff_ir(
        DeclaredRevision("v1", _ir()),
        DeclaredRevision("v2", _ir(field_type="int64")),
        external_consumer_state=ExternalConsumerState.VERIFIED_EMPTY,
    )

    assert result.returncode == 1
    assert _machine(result.stdout) == expected.to_dict()
    report = cast(dict[str, object], _machine(result.stdout)["report"])
    assert report["externalConsumerState"] == "verified_empty"


def test_policy_exit_code_is_reserved_and_never_emitted(tmp_path: Path) -> None:
    assert (
        diff_cli.EXIT_UNCHANGED,
        diff_cli.EXIT_CHANGED,
        diff_cli.EXIT_NOT_EVALUATED,
    ) == (0, 1, 2)
    assert diff_cli.EXIT_POLICY_BLOCKED == 3
    before = _write_ir(tmp_path / "before.json", _ir())
    after = _write_ir(tmp_path / "after.json", _ir(field_type="int64"))
    assert _cli(*_diff_args(before, after, "--json")).returncode != diff_cli.EXIT_POLICY_BLOCKED
