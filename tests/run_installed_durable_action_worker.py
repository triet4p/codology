"""Run the durable Action worker and report its installed package origin."""

from __future__ import annotations

import contextlib
import io
import json
import runpy
import sys
from pathlib import Path

import codology


def main() -> int:
    runner = Path(__file__).with_name("run_durable_action_process.py")
    captured = io.StringIO()
    try:
        with contextlib.redirect_stdout(captured):
            runpy.run_path(str(runner), run_name="__main__")
    except SystemExit as exc:
        if exc.code not in (None, 0):
            return int(exc.code)
    try:
        result = json.loads(captured.getvalue())
    except json.JSONDecodeError:
        print(captured.getvalue(), end="")
        return 2
    result["codology_origin"] = str(Path(codology.__file__).resolve())
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
