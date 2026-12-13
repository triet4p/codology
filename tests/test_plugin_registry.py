"""Host-selected plugin registry: registration, compatibility, activation.

Candidates and installed distributions are fakes at the metadata seam the
registry consumes; one test drives the real reference adapter descriptor
through activation with a host-built binding request. The observable
contract: factories run only on explicit activation of an allowlisted,
compatible, version-pinned plugin, and every refusal happens before the
factory (or, for unselected installed candidates, before any import).
"""

from __future__ import annotations

import importlib
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol, cast

import pytest

from codology.adapter_sdk import (
    AdapterBindingRequest,
    AdapterResource,
    BoundExternalAdapter,
    ReadCapability,
)
from codology.plugins import (
    PLUGIN_ENTRY_POINT_GROUP,
    DuplicatePluginId,
    IncompatiblePlugin,
    InvalidPluginDescriptor,
    InvalidPluginSelection,
    PluginActivationRefused,
    PluginAlreadyActive,
    PluginDescriptor,
    PluginFactory,
    PluginLoadRefused,
    PluginNotAllowed,
    PluginNotInstalled,
    PluginNotRegistered,
    PluginRegistry,
    PluginRegistryError,
    PluginSelection,
)
from examples.replenishment.action import build_order_snapshot

_API = "1"
_REFERENCE_SRC = (
    Path(__file__).resolve().parents[1]
    / "adapter_packages"
    / "replenishment_reference_adapter"
    / "src"
)


class _CountingFactory:
    """Factory double recording calls; behavior keyed by config ``mode``."""

    def __init__(self, handle: object = None) -> None:
        self.handle = handle if handle is not None else object()
        self.calls = 0
        self.configs: list[Mapping[str, object]] = []

    def __call__(self, config: Mapping[str, object]) -> object:
        self.calls += 1
        self.configs.append(config)
        mode = config.get("mode")
        if mode == "raise":
            raise RuntimeError("factory boom")
        if mode == "none":
            return None
        return self.handle


class _FakeDistribution:
    def __init__(self, name: str, version: str) -> None:
        self._name = name
        self._version = version

    @property
    def name(self) -> str:
        return self._name

    @property
    def version(self) -> str:
        return self._version


class _FakeCandidate:
    """Entry-point double: counts loads, returns a target or raises."""

    def __init__(
        self,
        name: str,
        dist: _FakeDistribution | None,
        target: object = None,
        *,
        fail_load: bool = False,
    ) -> None:
        self._name = name
        self._dist = dist
        self._target = target
        self._fail_load = fail_load
        self.load_calls = 0

    @property
    def name(self) -> str:
        return self._name

    @property
    def dist(self) -> _FakeDistribution | None:
        return self._dist

    def load(self) -> object:
        self.load_calls += 1
        if self._fail_load:
            raise AssertionError("this candidate must never be loaded")
        return self._target


class _ImportingCandidate(_FakeCandidate):
    """Candidate whose load would import a module that does not exist."""

    def load(self) -> object:
        self.load_calls += 1
        return importlib.import_module("codology_no_such_candidate_module")


def _descriptor(
    plugin_id: str,
    factory: _CountingFactory,
    *,
    version: str = "1.0.0",
    api_version: str = _API,
) -> PluginDescriptor:
    return PluginDescriptor(plugin_id, version, api_version, factory)


def _registry(*selections: PluginSelection) -> PluginRegistry:
    return PluginRegistry(supported_api_versions={_API}, selections=selections)


def test_register_holds_descriptor_without_calling_factory() -> None:
    factory = _CountingFactory()
    registry = _registry(PluginSelection("alpha.one", "1.0.0"))
    registry.register(_descriptor("alpha.one", factory))
    assert factory.calls == 0
    assert registry.registered_ids == ("alpha.one",)
    assert registry.active_ids == ()
    assert registry.active("alpha.one") is None
    assert not registry.is_active("alpha.one")


def test_duplicate_registration_refused_before_factory_and_original_intact() -> None:
    first = _CountingFactory()
    second = _CountingFactory()
    registry = _registry(PluginSelection("alpha.one", "1.0.0"))
    registry.register(_descriptor("alpha.one", first))
    with pytest.raises(DuplicatePluginId):
        registry.register(_descriptor("alpha.one", second))
    handle = registry.activate("alpha.one")
    assert handle is first.handle
    assert first.calls == 1
    assert second.calls == 0


def test_incompatible_api_refused_at_register_before_factory() -> None:
    factory = _CountingFactory()
    registry = _registry(PluginSelection("alpha.one", "1.0.0"))
    with pytest.raises(IncompatiblePlugin):
        registry.register(_descriptor("alpha.one", factory, api_version="99"))
    assert factory.calls == 0
    assert registry.registered_ids == ()


def test_activation_refuses_unknown_not_allowed_and_version_mismatch() -> None:
    unallowed = _CountingFactory()
    mismatched = _CountingFactory()
    registry = _registry(PluginSelection("alpha.pinned", "2.0.0"))
    registry.register(_descriptor("alpha.unallowed", unallowed))
    registry.register(_descriptor("alpha.pinned", mismatched, version="1.0.0"))
    with pytest.raises(PluginNotRegistered):
        registry.activate("alpha.absent")
    with pytest.raises(PluginNotAllowed, match="not on the host allowlist"):
        registry.activate("alpha.unallowed")
    with pytest.raises(PluginNotAllowed, match="pins"):
        registry.activate("alpha.pinned")
    assert unallowed.calls == 0
    assert mismatched.calls == 0
    assert registry.active_ids == ()


def test_activation_calls_factory_once_and_exposes_only_that_handle() -> None:
    factory = _CountingFactory()
    other = _CountingFactory()
    registry = _registry(
        PluginSelection("alpha.one", "1.0.0"),
        PluginSelection("alpha.two", "1.0.0"),
    )
    registry.register(_descriptor("alpha.one", factory))
    registry.register(_descriptor("alpha.two", other))
    handle = registry.activate("alpha.one", {"mode": "ok", "source": "host-owned"})
    assert handle is factory.handle
    assert factory.configs == [{"mode": "ok", "source": "host-owned"}]
    assert registry.active("alpha.one") is handle
    assert registry.is_active("alpha.one")
    assert registry.active("alpha.two") is None
    assert other.calls == 0
    with pytest.raises(PluginAlreadyActive):
        registry.activate("alpha.one")
    assert factory.calls == 1


def test_failed_activation_exposes_no_route_and_retry_can_succeed() -> None:
    factory = _CountingFactory()
    registry = _registry(PluginSelection("alpha.one", "1.0.0"))
    registry.register(_descriptor("alpha.one", factory))
    with pytest.raises(PluginActivationRefused):
        registry.activate("alpha.one", {"mode": "raise"})
    assert registry.active("alpha.one") is None
    assert not registry.is_active("alpha.one")
    with pytest.raises(PluginActivationRefused):
        registry.activate("alpha.one", {"mode": "none"})
    assert registry.active_ids == ()
    handle = registry.activate("alpha.one", {"mode": "ok"})
    assert handle is factory.handle
    assert factory.calls == 3


def test_invalid_descriptor_selection_and_registry_shapes() -> None:
    factory = _CountingFactory()
    with pytest.raises(InvalidPluginDescriptor):
        PluginDescriptor("not a plugin id", "1.0.0", _API, factory)
    with pytest.raises(InvalidPluginDescriptor):
        PluginDescriptor("alpha.one", "  ", _API, factory)
    with pytest.raises(InvalidPluginDescriptor):
        PluginDescriptor("alpha.one", "1.0.0", _API, cast(PluginFactory, "not-callable"))
    with pytest.raises(InvalidPluginSelection):
        PluginSelection("alpha.one", "")
    with pytest.raises(InvalidPluginSelection):
        _registry(
            PluginSelection("alpha.one", "1.0.0"),
            PluginSelection("alpha.one", "2.0.0"),
        )
    with pytest.raises(InvalidPluginSelection):
        PluginRegistry(supported_api_versions=set())


def test_installed_selection_loads_only_the_chosen_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = _CountingFactory()
    chosen = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", factory),
    )
    unselected = _FakeCandidate(
        "alpha.other",
        _FakeDistribution("other-dist", "1.0.0"),
        fail_load=True,
    )
    ghost = _ImportingCandidate("ghost.candidate", _FakeDistribution("ghost-dist", "1.0.0"))
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="Alpha_Dist"))
    monkeypatch.delitem(sys.modules, "codology_no_such_candidate_module", raising=False)
    registered = registry.register_installed(candidates=[chosen, unselected, ghost])
    assert registered == ("alpha.one",)
    assert chosen.load_calls == 1
    assert unselected.load_calls == 0
    assert "codology_no_such_candidate_module" not in sys.modules
    assert factory.calls == 0
    assert registry.active_ids == ()
    handle = registry.activate("alpha.one")
    assert handle is factory.handle
    assert factory.calls == 1


def test_installed_wrong_version_refused_before_any_load_registers_nothing() -> None:
    good_factory = _CountingFactory()
    good = _FakeCandidate(
        "alpha.good",
        _FakeDistribution("good-dist", "1.0.0"),
        _descriptor("alpha.good", good_factory),
    )
    stale = _FakeCandidate(
        "alpha.stale",
        _FakeDistribution("stale-dist", "0.9.0"),
        _descriptor("alpha.stale", _CountingFactory()),
    )
    registry = _registry(
        PluginSelection("alpha.good", "1.0.0", distribution="good-dist"),
        PluginSelection("alpha.stale", "1.0.0", distribution="stale-dist"),
    )
    with pytest.raises(PluginNotAllowed, match="does not match"):
        registry.register_installed(candidates=[good, stale])
    assert good.load_calls == 0
    assert stale.load_calls == 0
    assert good_factory.calls == 0
    assert registry.registered_ids == ()


def test_installed_duplicate_candidates_refused_before_load() -> None:
    first = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", _CountingFactory()),
    )
    second = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", _CountingFactory()),
    )
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    with pytest.raises(DuplicatePluginId):
        registry.register_installed(candidates=[first, second])
    assert first.load_calls == 0
    assert second.load_calls == 0
    assert registry.registered_ids == ()


def test_installed_duplicate_of_direct_registration_refused_before_load() -> None:
    direct = _CountingFactory()
    installed = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", _CountingFactory()),
    )
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    registry.register(_descriptor("alpha.one", direct))
    with pytest.raises(DuplicatePluginId):
        registry.register_installed(candidates=[installed])
    assert installed.load_calls == 0
    assert registry.active("alpha.one") is None
    assert registry.activate("alpha.one") is direct.handle


def test_installed_missing_selection_refused_and_loads_nothing() -> None:
    other = _FakeCandidate(
        "alpha.other",
        _FakeDistribution("other-dist", "1.0.0"),
        fail_load=True,
    )
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    with pytest.raises(PluginNotInstalled):
        registry.register_installed(candidates=[other])
    assert other.load_calls == 0
    assert registry.registered_ids == ()


def test_installed_descriptor_disagreement_refused_before_factory() -> None:
    factory = _CountingFactory()
    lying = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", factory, version="9.9.9"),
    )
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    with pytest.raises(IncompatiblePlugin):
        registry.register_installed(candidates=[lying])
    assert factory.calls == 0
    assert registry.registered_ids == ()


def test_installed_non_descriptor_and_load_failure_refused() -> None:
    plain = _FakeCandidate("alpha.one", _FakeDistribution("alpha-dist", "1.0.0"), target=object())
    registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    with pytest.raises(InvalidPluginDescriptor):
        registry.register_installed(candidates=[plain])
    assert registry.registered_ids == ()

    broken = _FakeCandidate("alpha.one", _FakeDistribution("alpha-dist", "1.0.0"), fail_load=True)
    registry2 = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
    with pytest.raises(PluginLoadRefused):
        registry2.register_installed(candidates=[broken])
    assert registry2.registered_ids == ()


class _RegistryNamespace(Protocol):
    entry_points: Callable[..., object]


def test_default_installed_path_reads_the_plugin_entry_point_group() -> None:
    factory = _CountingFactory()
    chosen = _FakeCandidate(
        "alpha.one",
        _FakeDistribution("alpha-dist", "1.0.0"),
        _descriptor("alpha.one", factory),
    )
    seen_groups: list[str | None] = []

    def fake_entry_points(*, group: str | None = None) -> list[_FakeCandidate]:
        seen_groups.append(group)
        return [chosen]

    module = cast(_RegistryNamespace, importlib.import_module("codology.plugins.registry"))
    original = module.entry_points
    module.entry_points = fake_entry_points
    try:
        registry = _registry(PluginSelection("alpha.one", "1.0.0", distribution="alpha-dist"))
        registered = registry.register_installed()
    finally:
        module.entry_points = original
    assert registered == ("alpha.one",)
    assert seen_groups == [PLUGIN_ENTRY_POINT_GROUP]
    assert chosen.load_calls == 1
    assert factory.calls == 0


def test_importing_plugins_loads_no_candidate_package() -> None:
    code = (
        "import sys; import codology.plugins; "
        "assert 'replenishment_reference_adapter' not in sys.modules; "
        "assert 'codology_no_such_candidate_module' not in sys.modules"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


class _ReferencePluginModule(Protocol):
    REFERENCE_PLUGIN: PluginDescriptor


class _ReferenceAdapterModule(Protocol):
    REFERENCE_MAPPING_VERSION: str

    def reference_resources(self) -> tuple[AdapterResource, ...]: ...


def test_reference_adapter_descriptor_activates_through_registry(tmp_path: Path) -> None:
    sys.path.insert(0, str(_REFERENCE_SRC))
    try:
        plugin_module = cast(
            _ReferencePluginModule,
            importlib.import_module("replenishment_reference_adapter.plugin"),
        )
        adapter_module = cast(
            _ReferenceAdapterModule,
            importlib.import_module("replenishment_reference_adapter"),
        )
    finally:
        sys.path.remove(str(_REFERENCE_SRC))
    descriptor = plugin_module.REFERENCE_PLUGIN
    assert descriptor.plugin_id == "replenishment.reference-read"
    assert descriptor.version == "0.1.0"
    resources = adapter_module.reference_resources()
    registry = _registry(
        PluginSelection(
            "replenishment.reference-read",
            "0.1.0",
            distribution="codology-replenishment-reference-adapter",
        )
    )
    registry.register(descriptor)
    with pytest.raises(PluginActivationRefused):
        registry.activate("replenishment.reference-read")
    assert not registry.is_active("replenishment.reference-read")

    source = tmp_path / "reference.db"
    sqlite3.connect(source).close()
    request = AdapterBindingRequest(
        build_order_snapshot(),
        resources,
        frozenset({ReadCapability.QUERY}),
        adapter_module.REFERENCE_MAPPING_VERSION,
    )
    handle = registry.activate(
        "replenishment.reference-read",
        {"binding_request": request, "source_path": source},
    )
    assert isinstance(handle, BoundExternalAdapter)
    assert registry.active("replenishment.reference-read") is handle
    close = getattr(handle, "close", None)
    if callable(close):
        close()
    with pytest.raises(PluginRegistryError):
        registry.activate("replenishment.missing")
