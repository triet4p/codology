"""Installed-plugin descriptor for the reference read adapter.

Publishing this descriptor under the ``codology.plugins.v1`` entry-point
group lets a host select this distribution by its Python metadata without
importing this package: a host that does not pin this plugin ID, this
distribution and this version never loads this module. Selection is not
activation — the factory below runs only when the host explicitly
activates the plugin through its registry, with its own binding request
and source path in the activation config.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import cast

from codology.adapter_sdk import (
    AdapterBindingRequest,
    BoundExternalAdapter,
    bind_external_adapter,
)
from codology.plugins import PluginDescriptor
from replenishment_reference_adapter.provider import sqlite_readonly_factory

REFERENCE_PLUGIN_ID = "replenishment.reference-read"
REFERENCE_PLUGIN_VERSION = "0.1.0"
REFERENCE_PLUGIN_API_VERSION = "1"


def _activate(config: Mapping[str, object]) -> BoundExternalAdapter:
    request = config.get("binding_request")
    if not isinstance(cast(object, request), AdapterBindingRequest):
        raise ValueError("activation config needs a 'binding_request'.")
    source = config.get("source_path")
    if not isinstance(source, (str, Path)):
        raise ValueError("activation config needs a 'source_path' (str or Path).")
    return bind_external_adapter(request, sqlite_readonly_factory(source))


REFERENCE_PLUGIN = PluginDescriptor(
    REFERENCE_PLUGIN_ID,
    REFERENCE_PLUGIN_VERSION,
    REFERENCE_PLUGIN_API_VERSION,
    _activate,
)

__all__ = [
    "REFERENCE_PLUGIN",
    "REFERENCE_PLUGIN_API_VERSION",
    "REFERENCE_PLUGIN_ID",
    "REFERENCE_PLUGIN_VERSION",
]
