"""Entry point for the layered check matrix: ``python -m conformance.layer_matrix``."""

from __future__ import annotations

import sys
from pathlib import Path

from conformance.layer_matrix.model import load_config
from conformance.layer_matrix.runner import run_matrix


def main(argv: list[str] | None = None) -> int:
    """Run the matrix and print both the human table and the canonical JSON."""
    args = sys.argv[1:] if argv is None else argv
    binary = Path(args[0]) if args else None
    outcome = run_matrix(load_config(binary=binary))
    print(outcome.summary())
    print(outcome.to_json())
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
