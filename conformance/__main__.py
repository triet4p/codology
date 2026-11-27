"""Entry point for the shared conformance runner.

Run from the repository root with ``uv run python -m conformance``. Exit 0 means
every target topology ran and passed, 2 means a target could not run and was
reported honestly, and 1 means an executed case failed.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

from conformance.runner import describe, run_all


def main(argv: Sequence[str] | None = None) -> int:
    """Run all cases and print the outcome without hiding missing backends."""
    outcome = run_all(describe(argv))
    print(outcome.summary())
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
