"""Entry point for the replenishment example commands."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from examples.replenishment.decision import run_decide
from examples.replenishment.read import run_read


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment",
        description="Run a replenishment example command.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    read_parser = subparsers.add_parser(
        "read",
        help="read typed products and traverse their warehouse and supplier links",
    )
    read_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    decide_parser = subparsers.add_parser(
        "decide",
        help="propose replenishment quantities from the declared Function (read-only)",
    )
    decide_parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the existing replenishment database file to read",
    )
    args = parser.parse_args(argv)
    if args.command == "read":
        return run_read(args.db)
    if args.command == "decide":
        return run_decide(args.db)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
