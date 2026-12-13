"""Installed-plugin descriptor for the reference read adapter.

Publishing this descriptor under the ``codology.plugins.v1`` entry-point
group lets a host select this distribution by its Python metadata without
importing this package: a host that does not pin this plugin ID, this
distribution and this version never loads this module. Selection is not
activation — the factory below runs only when the host explicitly
activates the plugin through its registry, with its own binding request
and source path in the activation config.

The descriptor also publishes lifecycle hooks. A host that passes a
``lifecycle_recorder`` callable in the activation config receives one
non-sensitive mark per lifecycle phase — the plugin ID, version and API
version only, never the source path or the binding request — and
deactivation closes the bound adapter. Without a recorder the hooks
still close the adapter on deactivation; they simply record nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from codology.adapter_sdk import (
    AdapterBindingRequest,
    BoundExternalAdapter,
    bind_external_adapter,
)
from codology.plugins import PluginDescriptor, PluginLifecycleContext
from replenishment_reference_adapter.provider import sqlite_readonly_factory

REFERENCE_PLUGIN_ID = "replenishment.reference-read"
REFERENCE_PLUGIN_VERSION = "0.1.0"
REFERENCE_PLUGIN_API_VERSION = "1"

#: Records one non-sensitive lifecycle mark string for the host.
LifecycleMarkRecorder = Callable[[str], None]

# One recorder per live handle, keyed by handle identity and removed when
# the handle is deactivated (including activation-failure cleanup).
_recorders: dict[int, LifecycleMarkRecorder] = {}


def _mark(phase_word: str, context: PluginLifecycleContext) -> str:
    return f"{phase_word} {context.plugin_id}@{context.version} (api {context.api_version})"


def _on_activate(handle: object, context: PluginLifecycleContext) -> None:
    recorder = _recorders.get(id(handle))
    if recorder is not None:
        recorder(_mark("activated", context))


def _on_deactivate(handle: object, context: PluginLifecycleContext) -> None:
    recorder = _recorders.pop(id(handle), None)
    try:
        if recorder is not None:
            recorder(_mark("deactivated", context))
    finally:
        if isinstance(handle, BoundExternalAdapter):
            handle.close()


def _activate(config: Mapping[str, object]) -> BoundExternalAdapter:
    request = config.get("binding_request")
    if not isinstance(cast(object, request), AdapterBindingRequest):
        raise ValueError("activation config needs a 'binding_request'.")
    source = config.get("source_path")
    if not isinstance(source, (str, Path)):
        raise ValueError("activation config needs a 'source_path' (str or Path).")
    recorder_value = config.get("lifecycle_recorder")
    recorder: LifecycleMarkRecorder | None = None
    if recorder_value is not None:
        if not callable(recorder_value):
            raise ValueError("activation config 'lifecycle_recorder' must be callable.")
        recorder = cast(LifecycleMarkRecorder, recorder_value)
    bound = bind_external_adapter(
        cast(AdapterBindingRequest, request), sqlite_readonly_factory(source)
    )
    if recorder is not None:
        _recorders[id(bound)] = recorder
    return bound


REFERENCE_PLUGIN = PluginDescriptor(
    REFERENCE_PLUGIN_ID,
    REFERENCE_PLUGIN_VERSION,
    REFERENCE_PLUGIN_API_VERSION,
    _activate,
    on_activate=_on_activate,
    on_deactivate=_on_deactivate,
)

__all__ = [
    "REFERENCE_PLUGIN",
    "REFERENCE_PLUGIN_API_VERSION",
    "REFERENCE_PLUGIN_ID",
    "REFERENCE_PLUGIN_VERSION",
]
