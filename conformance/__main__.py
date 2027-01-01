"""Entry point for the shared conformance runner.

Run from the repository root with ``uv run python -m conformance``. Exit 0 means
every target topology ran and passed, 2 means a target could not run and was
reported honestly, and 1 means an executed case failed. Pass ``--matrix`` to
append the layered check matrix; the baseline lane keeps its original behavior.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from conformance.layer_matrix import load_config, run_matrix
from conformance.runner import describe, run_all


def main(argv: Sequence[str] | None = None) -> int:
    """Run all cases and print the outcome without hiding missing backends."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    with_matrix = "--matrix" in arguments
    if with_matrix:
        arguments.remove("--matrix")
    outcome = run_all(describe(arguments))
    print(outcome.summary())
    if not with_matrix:
        return outcome.exit_code
    binary = Path(arguments[1]) if len(arguments) > 1 else None
    matrix = run_matrix(load_config(binary=binary))
    print()
    print(matrix.summary())
    print(matrix.to_json())
    codes = (outcome.exit_code, matrix.exit_code)
    return 1 if 1 in codes else max(codes)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
