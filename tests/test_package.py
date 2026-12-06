from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import codology
import codology.declarations


def test_package_imports_and_reports_a_version() -> None:
    assert codology.__version__ == "0.1.0"


def test_declarations_import_does_not_pull_runtime_layers() -> None:
    code = (
        "import sys; import codology, codology.declarations; "
        "loaded = [m for m in sys.modules "
        "if m.startswith(('codology.host', 'codology.adapters'))]; "
        "assert not loaded, loaded; "
        "assert 'argon2' not in sys.modules; "
        "assert 'psycopg' not in sys.modules; "
        "assert codology.__version__ == '0.1.0'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_declarations_expose_the_handler_convention_name() -> None:
    assert codology.declarations.HANDLER_NAME == "handler"
