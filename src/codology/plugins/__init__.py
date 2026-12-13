"""Host-selected plugin registry.

This submodule is the host-facing entry: the host declares the plugin API
versions it supports and an allowlist of exact plugin selections, holds
candidate descriptors in a :class:`PluginRegistry`, and activates a plugin
explicitly. Installed-but-unselected distributions are never imported;
selection from installed packages reads Python distribution metadata and
loads only the candidate the host pinned. Registration, allowance and
activation are separate host acts — see :mod:`codology.plugins.registry`.
Lifecycle hooks (``on_activate``/``on_deactivate`` on the descriptor) run
only through that registry's activate/deactivate calls, in the order and
with the cleanup the registry module publishes.
"""

from codology.plugins.registry import (
    PLUGIN_ENTRY_POINT_GROUP,
    DuplicatePluginId,
    IncompatiblePlugin,
    InvalidPluginDescriptor,
    InvalidPluginSelection,
    PluginActivateHook,
    PluginActivationRefused,
    PluginAlreadyActive,
    PluginDeactivateHook,
    PluginDeactivationRefused,
    PluginDescriptor,
    PluginFactory,
    PluginLifecycleContext,
    PluginLoadRefused,
    PluginNotActive,
    PluginNotAllowed,
    PluginNotInstalled,
    PluginNotRegistered,
    PluginRegistry,
    PluginRegistryError,
    PluginSelection,
)

__all__ = [
    "PLUGIN_ENTRY_POINT_GROUP",
    "DuplicatePluginId",
    "IncompatiblePlugin",
    "InvalidPluginDescriptor",
    "InvalidPluginSelection",
    "PluginActivateHook",
    "PluginActivationRefused",
    "PluginAlreadyActive",
    "PluginDeactivateHook",
    "PluginDeactivationRefused",
    "PluginDescriptor",
    "PluginFactory",
    "PluginLifecycleContext",
    "PluginLoadRefused",
    "PluginNotActive",
    "PluginNotAllowed",
    "PluginNotInstalled",
    "PluginNotRegistered",
    "PluginRegistry",
    "PluginRegistryError",
    "PluginSelection",
]
