"""Packaging metadata checks for the opt-in PostgreSQL extra."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]


def _project() -> dict[str, object]:
    return cast(
        dict[str, object], tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    )


def _lock() -> dict[str, object]:
    return cast(dict[str, object], tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8")))


def _declared() -> dict[str, object]:
    return cast(dict[str, object], _project()["project"])


def _extras() -> dict[str, list[str]]:
    return cast(dict[str, list[str]], _declared()["optional-dependencies"])


def test_base_distribution_declares_no_postgresql_driver() -> None:
    base = cast(list[str], _declared()["dependencies"])
    assert base == []
    assert "psycopg" not in json.dumps(_extras().get("host", []))


def test_postgres_extra_is_an_explicit_opt_in() -> None:
    assert _extras()["postgres"] == ["psycopg[binary]==3.3.9"]


def test_no_dependency_declaration_names_a_conformance_tree() -> None:
    declarations = json.dumps(
        [_project().get("project"), _project().get("dependency-groups"), _lock()]
    )
    assert "conformance" not in declarations


def test_lock_records_the_postgres_extra_separately_from_base() -> None:
    packages = cast(list[dict[str, object]], _lock()["package"])
    codology = [item for item in packages if item.get("name") == "codology"]
    assert len(codology) == 1
    metadata = cast(dict[str, object], codology[0]["metadata"])
    assert "postgres" in cast(list[str], metadata["provides-extras"])
    requires = json.dumps(cast(list[object], metadata["requires-dist"]))
    assert "psycopg" in requires
    assert "extra == 'postgres'" in requires
