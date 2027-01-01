from __future__ import annotations

import ast
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

_PACKAGE = "codology"
_SCOPE = {
    "actions.ledger",
    "actions.results",
    "actions.decision",
    "actions.waiting",
    "actions.outbox",
    "actions.relay",
    "actions.engine",
    "actions.resume",
    "actions.function_call",
    "adapters.value_codec",
    "adapters.sqlite.provider",
    "adapters.sqlite.relay",
    "adapters.sqlite.resume",
    "adapters.sqlite.link_routes",
    "adapters.sqlite.set_read",
    "adapters.sqlite.preflight",
    "adapters.sqlite.typed_provider",
    "adapters.postgres.relay",
    "adapters.postgres.redrive",
    "adapters.postgres.containment",
}


def _provider(target: str) -> bool:
    module = target.removeprefix(f"{_PACKAGE}.").split(".", maxsplit=1)[0]
    return (
        module == "adapter" or module.startswith(("postgres_", "sqlite_")) or module == "adapters"
    )


def _host_or_fixture(target: str) -> bool:
    module = target.removeprefix(f"{_PACKAGE}.").split(".", maxsplit=1)[0]
    return module == "host" or target.split(".", maxsplit=1)[0] in {"examples", "conformance"}


def _forbidden_rule(source: str, target: str) -> str | None:
    source_module = source.removeprefix("actions.")
    if source_module.startswith("adapters.postgres."):
        source_module = "postgres_" + source_module.rsplit(".", maxsplit=1)[-1]
    parts = target.removeprefix(f"{_PACKAGE}.").split(".", maxsplit=1)
    module = (
        parts[1].rsplit(".", maxsplit=1)[-1]
        if parts[0] in {"actions", "adapters"} and len(parts) > 1
        else parts[0]
    )
    if source_module in {"ledger", "results", "decision", "waiting"}:
        if module in {"engine", "resume"}:
            return "contracts must not depend upward on runtime coordinators"
        if module in {"relay", "relay_adapter"}:
            return "contracts must not depend on effect delivery"
        if _provider(target):
            return "contracts must not depend on concrete providers"
        if _host_or_fixture(target):
            return "contracts must not depend on host/example/conformance wiring"
    elif source_module == "outbox":
        if module in {"relay", "relay_adapter"}:
            return "outbox intent must not depend on relay delivery"
        if _provider(target):
            return "outbox intent must not depend on concrete providers"
        if _host_or_fixture(target):
            return "outbox intent must not depend on host/example/conformance wiring"
    elif source_module == "relay":
        if module in {"outbox", "engine", "resume", "decision"}:
            return "relay delivery must not depend on intent producers or runtime coordinators"
        if module == "relay_adapter" or _provider(target):
            return "relay protocol must not depend on concrete storage providers"
        if _host_or_fixture(target):
            return "relay delivery must not depend on host/example/conformance wiring"
    elif source_module in {"engine", "resume", "decision"}:
        if module == "relay_adapter":
            return "runtime coordinators must not depend on relay storage"
        if _provider(target):
            return "runtime coordinators must not depend on concrete providers"
        if _host_or_fixture(target):
            return "runtime coordinators must not depend on host/example/conformance wiring"
    elif source_module == "function_call":
        if _host_or_fixture(target):
            return "the portable function gate must not depend on host/example/conformance wiring"
        if _provider(target) and target != f"{_PACKAGE}.adapters.value_codec":
            return "the portable function gate must not depend on concrete providers"
    elif source_module in {"postgres_relay", "postgres_redrive", "postgres_containment"}:
        if module in {"outbox", "engine", "resume", "decision", "relay_adapter"}:
            return (
                "PostgreSQL effect providers must not depend on intent producers, "
                "runtime coordinators, or SQLite relay storage"
            )
        if _host_or_fixture(target):
            return "PostgreSQL effect providers must not depend on host/example/conformance wiring"
        if _provider(target):
            if (
                source_module in {"postgres_redrive", "postgres_containment"}
                and target == f"{_PACKAGE}.adapters.postgres.relay"
            ):
                return None
            return "PostgreSQL effect providers must not depend on other concrete providers"
    return None


def _relative_base(source: str, level: int, module: str | None) -> str:
    package_parts = [_PACKAGE, *source.split(".")[:-1]]
    keep = len(package_parts) - level + 1
    base_parts = package_parts[:keep]
    if module:
        base_parts.extend(module.split("."))
    return ".".join(base_parts)


def _import_targets(source: str, node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    base = _relative_base(source, node.level, node.module) if node.level else node.module or ""
    if not node.module:
        return [f"{base}.{alias.name}".strip(".") for alias in node.names]
    if base == _PACKAGE:
        return [f"{base}.{alias.name}" for alias in node.names]
    return [base]


def _dynamic_imports(tree: ast.Module) -> list[ast.Call]:
    importlib_names = {"importlib"}
    import_module_names = {"import_module"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "importlib":
                    importlib_names.add(alias.asname or "importlib")
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for alias in node.names:
                if alias.name == "import_module":
                    import_module_names.add(alias.asname or alias.name)

    calls: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if (
            isinstance(function, ast.Name)
            and function.id == "__import__"
            or isinstance(function, ast.Name)
            and function.id in import_module_names
            or (
                isinstance(function, ast.Attribute)
                and function.attr == "import_module"
                and isinstance(function.value, ast.Name)
                and function.value.id in importlib_names
            )
        ):
            calls.append(node)
    return calls


def _violations(sources: Mapping[str, str]) -> list[str]:
    violations: list[str] = []
    for source, text in sorted(sources.items()):
        tree = ast.parse(text, filename=f"{_PACKAGE}/{source.replace('.', '/')}.py")
        dynamic_calls = _dynamic_imports(tree)
        for _node in dynamic_calls:
            violations.append(
                f"{_PACKAGE}.{source} -> <dynamic import> [dynamic imports are forbidden]"
            )
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for target in _import_targets(source, node):
                rule = _forbidden_rule(source, target)
                if rule:
                    violations.append(f"{_PACKAGE}.{source} -> {target} [{rule}]")
    return violations


def _repository_sources() -> dict[str, str]:
    package = Path(__file__).resolve().parents[1] / "src" / _PACKAGE
    return {
        module: (package / Path(*module.split("."))).with_suffix(".py").read_text(encoding="utf-8")
        for module in sorted(_SCOPE)
    }


def test_selected_recovery_and_effect_imports_follow_boundaries() -> None:
    violations = _violations(_repository_sources())
    assert not violations, "Import boundary violations:\n" + "\n".join(violations)


def test_allowed_nested_dependency_edge_passes() -> None:
    assert (
        _violations(
            {
                "actions.engine": "def invoke():\n"
                "    from codology.actions.outbox import EffectIntent\n"
            }
        )
        == []
    )
    assert (
        _violations({"adapters.sqlite.relay": "from codology.actions.relay import RelayStore\n"})
        == []
    )


def test_postgres_effect_provider_composition_edges_are_allowed() -> None:
    relay_import = "from codology.actions.relay import RelayStore\n"
    pg_connect = "from codology.adapters.postgres.relay import _connect\n"
    assert _violations({"adapters.postgres.relay": relay_import}) == []
    assert _violations({"adapters.postgres.redrive": pg_connect}) == []
    assert _violations({"adapters.postgres.containment": pg_connect}) == []


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("adapters.postgres.relay", "actions.engine"),
        ("adapters.postgres.redrive", "host.console"),
        ("adapters.postgres.containment", "adapters.postgres.unit"),
    ],
)
def test_postgres_effect_providers_reject_forbidden_edges(source: str, target: str) -> None:
    violations = _violations({source: f"from codology.{target} import placeholder\n"})
    assert len(violations) == 1
    assert violations[0].startswith(f"codology.{source} -> codology.{target} [")


def test_forbidden_nested_edge_fails_with_source_target_and_rule() -> None:
    violations = _violations(
        {"actions.outbox": "def register():\n    from codology.actions.relay import RelayStore\n"}
    )
    assert violations == [
        "codology.actions.outbox -> codology.actions.relay "
        "[outbox intent must not depend on relay delivery]"
    ]


@pytest.mark.parametrize(
    "source",
    [
        "def load():\n    __import__('codology.actions.relay')\n",
        "import importlib as loader\ndef load():\n"
        "    loader.import_module('codology.actions.relay')\n",
        "from importlib import import_module as load_module\n"
        "def load():\n    load_module('codology.actions.relay')\n",
    ],
)
def test_dynamic_import_mechanisms_are_rejected(source: str) -> None:
    violations = _violations({"actions.outbox": source})
    assert len(violations) == 1
    assert violations[0].startswith(
        "codology.actions.outbox -> <dynamic import> [dynamic imports are forbidden]"
    )


def test_runtime_entry_point_imports_pull_no_backend_sdk_or_host_layer() -> None:
    code = (
        "import sys; "
        "import codology, codology.actions.engine, codology.actions.planning, "
        "codology.actions.binding, codology.actions.ledger, codology.actions.results, "
        "codology.actions.ports, codology.actions.function_call, codology.actions.outbox, "
        "codology.actions.relay, codology.read.query, codology.read.schema, "
        "codology.read.mapping, codology.adapters.sqlite.provider, "
        "codology.adapters.sqlite.preflight, codology.adapters.sqlite.relay, "
        "codology.adapters.sqlite.schema_migration; "
        "forbidden = ("
        "'codology.host', 'codology.adapters.postgres', 'codology.adapters.databricks', "
        "'codology.evolution', 'codology.artifacts', 'codology.plugins', 'codology.adapter_sdk'); "
        "loaded = sorted(m for m in sys.modules if m.startswith(forbidden)); "
        "assert not loaded, loaded; "
        "sdk = sorted(m for m in sys.modules if m.split('.', 1)[0] in "
        "('psycopg', 'psycopg2', 'databricks', 'argon2', 'pydantic')); "
        "assert not sdk, sdk; "
        "assert codology.__version__ == '0.1.0'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_documented_public_import_paths_remain_available() -> None:
    from codology import LocalReceiver, RelayStore, deliver_committed, read_effect_status
    from codology.actions.engine import invoke
    from codology.actions.engine import reconcile as engine_reconcile
    from codology.actions.results import reconcile
    from codology.actions.resume import reconcile_execution, resume

    assert all(
        callable(symbol)
        for symbol in (
            LocalReceiver,
            RelayStore,
            deliver_committed,
            read_effect_status,
            invoke,
            engine_reconcile,
            reconcile,
            reconcile_execution,
            resume,
        )
    )
