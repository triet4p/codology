"""Materialize reproducible B/C experiment inputs into a caller-selected directory."""

from __future__ import annotations

import argparse
from pathlib import Path

from conformance.evolution import FIXTURE_ROOT, write_experiment_fixtures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    fixtures = FIXTURE_ROOT.resolve()
    if output == fixtures or output.is_relative_to(fixtures) or fixtures.is_relative_to(output):
        parser.error("--output must not overlap the checked-in fixture directory")
    count = write_experiment_fixtures(output)
    print(f"Generated {count} B/C experiment input files.")


if __name__ == "__main__":
    main()
