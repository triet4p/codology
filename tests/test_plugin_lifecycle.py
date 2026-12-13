"""Plugin lifecycle: published hook order, authority and cleanup.

Fakes record every factory/hook call against an allocated resource so the
observable contract is exact: hooks run only through the host registry's
activate/deactivate calls, activation failures after the factory built a
handle run the deactivate hook once as cleanup, repeated requests never
repeat lifecycle side effects, and a committed business result obtained
before a faulty teardown stands unchanged. One test drives the real
reference adapter descriptor and the real engine commit/replay path.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

import dataclasses
import importlib
import sqlite3
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol, cast

import pytest

from codology.actions.engine import invoke
from codology.plugins import (
    InvalidPluginDescriptor,
    PluginActivationRefused,
    PluginAlreadyActive,
    PluginDeactivationRefused,
    PluginDescriptor,
    PluginLifecycleContext,
    PluginNotActive,
    PluginNotRegistered,
    PluginRegistry,
    PluginSelection,
)
from tests.test_invoke import (
    _APPROVE,
    _APPROVE_KEY,
    _BUDGET_KEY,
    _ORDER_KEY,
    _bound,
    _database,
    _grant,
    _linked,
    _orders,
    _principal,
    _provider,
    _ref,
)

_API = "1"
_REFERENCE_SRC = (
    Path(__file__).resolve().parents[1]
    / "adapter_packages"
    / "replenishment_reference_adapter"
    / "src"
)

_LEDGER_DDL = """
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL,
    request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL, action_version TEXT NOT NULL, status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
CREATE INDEX ledger_execution ON request_ledger(execution_id);
"""


class _Resource:
    """A handle-shaped allocation the deactivate hook must clean up."""

    def __init__(self, plugin_id: str) -> None:
        self.plugin_id = plugin_id
        self.closed = False
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True


class _LifecyclePlugin:
    """Factory plus hooks recording an exact event trace in ``events``."""

    def __init__(
        self,
        plugin_id: str,
        events: list[str],
        *,
        fail_activate: bool = False,
        fail_deactivate: bool = False,
        fail_factory_after_allocate: bool = False,
    ) -> None:
        self.plugin_id = plugin_id
        self.events = events
        self.fail_activate = fail_activate
        self.fail_deactivate = fail_deactivate
        self.fail_factory_after_allocate = fail_factory_after_allocate
        self.resources: list[_Resource] = []
        self.contexts: list[PluginLifecycleContext] = []
        self.active_during_activate: list[bool] = []
        self.registry: PluginRegistry | None = None

    def factory(self, config: Mapping[str, object]) -> _Resource:
        self.events.append(f"factory:{self.plugin_id}")
        resource = _Resource(self.plugin_id)
        self.resources.append(resource)
        if self.fail_factory_after_allocate:
            # The factory owns cleanup of its own partial construction:
            # no handle escaped, so the registry has nothing to clean.
            resource.close()
            raise ValueError("factory failed after allocating")
        return resource

    def on_activate(self, handle: object, context: PluginLifecycleContext) -> None:
        self.events.append(f"activate:{context.plugin_id}")
        self.contexts.append(context)
        if self.registry is not None:
            self.active_during_activate.append(self.registry.is_active(context.plugin_id))
        if self.fail_activate:
            raise ValueError("activation hook failed")

    def on_deactivate(self, handle: object, context: PluginLifecycleContext) -> None:
        self.events.append(f"deactivate:{context.plugin_id}")
        self.contexts.append(context)
        cast(_Resource, handle).close()
        if self.fail_deactivate:
            raise ValueError("deactivation hook failed")

    def descriptor(self) -> PluginDescriptor:
        return PluginDescriptor(
            self.plugin_id,
            "1.0.0",
            _API,
            self.factory,
            on_activate=self.on_activate,
            on_deactivate=self.on_deactivate,
        )


def _registry_with(plugins: list[_LifecyclePlugin]) -> PluginRegistry:
    registry = PluginRegistry(
        supported_api_versions={_API},
        selections=[PluginSelection(plugin.plugin_id, "1.0.0") for plugin in plugins],
    )
    for plugin in plugins:
        plugin.registry = registry
        registry.register(plugin.descriptor())
    return registry


def test_start_stop_order_and_reverse_stop() -> None:
    events: list[str] = []
    plugins = [_LifecyclePlugin(name, events) for name in ("alpha.one", "beta.two", "gamma.3")]
    registry = _registry_with(plugins)

    for plugin in plugins:
        registry.activate(plugin.plugin_id)

    assert events == [
        "factory:alpha.one",
        "activate:alpha.one",
        "factory:beta.two",
        "activate:beta.two",
        "factory:gamma.3",
        "activate:gamma.3",
    ]
    assert registry.active_ids == ("alpha.one", "beta.two", "gamma.3")
    assert plugins[0].active_during_activate == [False]

    stopped = registry.deactivate_all()

    assert stopped == ("gamma.3", "beta.two", "alpha.one")
    assert events[6:] == [
        "deactivate:gamma.3",
        "deactivate:beta.two",
        "deactivate:alpha.one",
    ]
    assert registry.active_ids == ()
    assert all(plugin.resources[0].closed for plugin in plugins)


def test_activate_hook_failure_cleans_up_factory_resource_and_exposes_nothing() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events, fail_activate=True)
    registry = _registry_with([plugin])

    with pytest.raises(PluginActivationRefused):
        registry.activate("alpha.one")

    assert events == ["factory:alpha.one", "activate:alpha.one", "deactivate:alpha.one"]
    assert plugin.resources[0].closed
    assert plugin.resources[0].close_calls == 1
    assert not registry.is_active("alpha.one")
    assert registry.active("alpha.one") is None

    plugin.fail_activate = False
    handle = registry.activate("alpha.one")
    assert handle is plugin.resources[1]
    assert handle is not plugin.resources[0]
    assert registry.is_active("alpha.one")


def test_cleanup_hook_failure_never_masks_activation_refusal() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events, fail_activate=True, fail_deactivate=True)
    registry = _registry_with([plugin])

    with pytest.raises(PluginActivationRefused):
        registry.activate("alpha.one")

    assert events == ["factory:alpha.one", "activate:alpha.one", "deactivate:alpha.one"]
    assert not registry.is_active("alpha.one")


def test_factory_failure_after_allocating_owns_its_partial_cleanup() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events, fail_factory_after_allocate=True)
    registry = _registry_with([plugin])

    with pytest.raises(PluginActivationRefused):
        registry.activate("alpha.one")

    # No handle escaped the factory, so no hook ran; the factory closed
    # its own partial allocation before raising.
    assert events == ["factory:alpha.one"]
    assert plugin.resources[0].closed
    assert not registry.is_active("alpha.one")


def test_repeated_requests_never_repeat_lifecycle() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events)
    registry = _registry_with([plugin])
    registry.activate("alpha.one")
    first_events = list(events)

    with pytest.raises(PluginAlreadyActive):
        registry.activate("alpha.one")
    assert events == first_events
    assert len(plugin.resources) == 1

    registry.deactivate("alpha.one")
    stopped_events = list(events)
    with pytest.raises(PluginNotActive):
        registry.deactivate("alpha.one")
    with pytest.raises(PluginNotRegistered):
        registry.deactivate("alpha.missing")
    assert events == stopped_events
    assert plugin.resources[0].close_calls == 1

    handle = registry.activate("alpha.one")
    assert handle is plugin.resources[1]
    assert events == stopped_events + ["factory:alpha.one", "activate:alpha.one"]


def test_deactivate_hook_failure_withdraws_plugin_and_never_reruns() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events, fail_deactivate=True)
    registry = _registry_with([plugin])
    registry.activate("alpha.one")

    with pytest.raises(PluginDeactivationRefused):
        registry.deactivate("alpha.one")

    assert not registry.is_active("alpha.one")
    assert registry.active("alpha.one") is None
    assert plugin.resources[0].closed
    with pytest.raises(PluginNotActive):
        registry.deactivate("alpha.one")
    assert events == ["factory:alpha.one", "activate:alpha.one", "deactivate:alpha.one"]


def test_deactivate_all_attempts_every_plugin_after_a_failure() -> None:
    events: list[str] = []
    plugins = [
        _LifecyclePlugin("alpha.one", events),
        _LifecyclePlugin("beta.two", events, fail_deactivate=True),
        _LifecyclePlugin("gamma.3", events),
    ]
    registry = _registry_with(plugins)
    for plugin in plugins:
        registry.activate(plugin.plugin_id)

    with pytest.raises(PluginDeactivationRefused, match="beta\\.two"):
        registry.deactivate_all()

    assert events[6:] == [
        "deactivate:gamma.3",
        "deactivate:beta.two",
        "deactivate:alpha.one",
    ]
    assert registry.active_ids == ()


def test_lifecycle_context_carries_no_authority() -> None:
    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events)
    registry = _registry_with([plugin])
    registry.activate("alpha.one", {"secret": "host-only-config-value"})
    registry.deactivate("alpha.one")

    activate_context, deactivate_context = plugin.contexts
    assert (
        activate_context.plugin_id,
        activate_context.version,
        activate_context.api_version,
        activate_context.phase,
    ) == ("alpha.one", "1.0.0", _API, "activate")
    assert deactivate_context.phase == "deactivate"
    for context in plugin.contexts:
        assert {field.name for field in dataclasses.fields(context)} == {
            "plugin_id",
            "version",
            "api_version",
            "phase",
        }
        for forbidden in ("config", "grant", "unit_of_work", "uow", "principal", "handle"):
            assert not hasattr(context, forbidden)
        assert "host-only-config-value" not in repr(context)
    with pytest.raises(dataclasses.FrozenInstanceError):
        activate_context.phase = "deactivate"  # type: ignore[misc]

    factory = plugin.factory
    with pytest.raises(InvalidPluginDescriptor):
        PluginDescriptor(
            "alpha.one",
            "1.0.0",
            _API,
            factory,
            on_activate=cast(object, "not-callable"),  # type: ignore[arg-type]
        )
    with pytest.raises(InvalidPluginDescriptor):
        PluginDescriptor(
            "alpha.one",
            "1.0.0",
            _API,
            factory,
            on_deactivate=cast(object, "not-callable"),  # type: ignore[arg-type]
        )


class _ReferencePluginModule(Protocol):
    REFERENCE_PLUGIN: PluginDescriptor


class _ReferenceAdapterModule(Protocol):
    REFERENCE_MAPPING_VERSION: str

    def reference_resources(self) -> tuple[object, ...]: ...


def _reference_modules() -> tuple[PluginDescriptor, _ReferenceAdapterModule]:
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
    return plugin_module.REFERENCE_PLUGIN, adapter_module


def test_reference_plugin_records_non_sensitive_marks_and_closes_on_stop(
    tmp_path: Path,
) -> None:
    from codology.adapter_sdk import (
        AdapterBindingRequest,
        AdapterResource,
        BoundExternalAdapter,
        ReadCapability,
    )
    from examples.replenishment.action import build_order_snapshot

    descriptor, adapter_module = _reference_modules()
    source = tmp_path / "reference-lifecycle.db"
    sqlite3.connect(source).close()
    request = AdapterBindingRequest(
        build_order_snapshot(),
        cast(tuple[AdapterResource, ...], adapter_module.reference_resources()),
        frozenset({ReadCapability.QUERY}),
        adapter_module.REFERENCE_MAPPING_VERSION,
    )
    marks: list[str] = []
    registry = PluginRegistry(
        supported_api_versions={_API},
        selections=[
            PluginSelection(
                "replenishment.reference-read",
                "0.1.0",
                distribution="codology-replenishment-reference-adapter",
            )
        ],
    )
    registry.register(descriptor)
    handle = registry.activate(
        "replenishment.reference-read",
        {
            "binding_request": request,
            "source_path": source,
            "lifecycle_recorder": marks.append,
        },
    )
    assert isinstance(handle, BoundExternalAdapter)
    assert marks == ["activated replenishment.reference-read@0.1.0 (api 1)"]

    registry.deactivate("replenishment.reference-read")

    assert marks == [
        "activated replenishment.reference-read@0.1.0 (api 1)",
        "deactivated replenishment.reference-read@0.1.0 (api 1)",
    ]
    assert str(source) not in " ".join(marks)
    with pytest.raises(Exception, match="closed"):
        handle.require(ReadCapability.QUERY)
    assert not registry.is_active("replenishment.reference-read")


def test_commit_before_faulty_teardown_stands_and_replay_reruns_no_lifecycle(
    tmp_path: Path,
) -> None:
    path = _database(tmp_path)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(_LEDGER_DDL)
        connection.commit()
    finally:
        connection.close()

    events: list[str] = []
    plugin = _LifecyclePlugin("alpha.one", events, fail_deactivate=True)
    registry = _registry_with([plugin])
    registry.activate("alpha.one")

    principal = _principal(_APPROVE)
    provider = _provider(path)
    ref = _ref(provider, principal, _grant(_ORDER_KEY), _ORDER_KEY)
    parameters = {"order": ref, "reason": "approved after budget check"}
    grants = {
        _ORDER_KEY: _grant(_ORDER_KEY),
        _BUDGET_KEY: _grant(_BUDGET_KEY),
    }

    def run() -> object:
        return invoke(
            linked=_linked(),
            action=_APPROVE_KEY,
            bound=_bound(_APPROVE_KEY),
            provider=_provider(path),
            principal=principal,
            grants=grants,
            parameters=parameters,
            request_key="req-lifecycle-1",
        )

    committed = run()
    assert committed.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert _orders(path) == ("APPROVED", 40_000, 2)

    replayed = run()
    assert replayed.execution is not None and replayed.execution.deduplicated is True  # type: ignore[attr-defined]
    assert _orders(path) == ("APPROVED", 40_000, 2)
    with pytest.raises(PluginAlreadyActive):
        registry.activate("alpha.one")
    assert events == ["factory:alpha.one", "activate:alpha.one"]

    with pytest.raises(PluginDeactivationRefused):
        registry.deactivate("alpha.one")

    # Teardown failed after the commit; the committed outcome is untouched.
    assert events == ["factory:alpha.one", "activate:alpha.one", "deactivate:alpha.one"]
    assert not registry.is_active("alpha.one")
    assert committed.attempt.code == "COMMITTED"  # type: ignore[attr-defined]
    assert _orders(path) == ("APPROVED", 40_000, 2)
    with pytest.raises(PluginNotActive):
        registry.deactivate("alpha.one")
    assert events.count("deactivate:alpha.one") == 1
