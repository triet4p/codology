"""The host acceptance CLI proves the assembled lane through its public entry."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

CASES = (
    "function-authority",
    "guard-and-field-remap",
    "pinned-approval-resume",
    "fast-and-resume-reconcile",
    "composed-host-entry",
)


def test_host_acceptance_cli_reaches_pass_with_every_named_case() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "examples.conditional_approval.host_acceptance"],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
        timeout=300,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    report = cast(dict[str, object], json.loads(result.stdout))
    assert set(report) == {"status", "cases"}
    assert report["status"] == "PASS"
    assert tuple(cast(list[str], report["cases"])) == CASES
