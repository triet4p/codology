"""Host-owned plugin registration, compatibility checks and activation.

A plugin is trusted in-process code, not a sandbox boundary: this module
decides only which already-installed or host-imported candidate may run,
never whether running it is safe. Four states stay distinct and none
implies the next:

- *installed*: the distribution is present in the environment. Package
  managers decide that; nothing here imports it by virtue of presence.
- *registered*: the host holds a :class:`PluginDescriptor` for it in this
  registry. Registering a descriptor never calls its factory.
- *allowed*: a :class:`PluginSelection` in the registry's allowlist pins
  the exact plugin ID, the exact version and, for the installed path, the
  exact distribution. Activation without a matching selection refuses.
- *active*: the host explicitly activated the plugin and its factory
  returned a handle. Only then is a route exposed.

The installed path reads Python package metadata only: distributions are
matched by entry-point name, distribution name and distribution version
before any candidate is loaded, so an unselected candidate is never
imported. Loading the selected candidate yields its descriptor; the
descriptor's ID and version must agree with the selection and its plugin
API version must be one the host supports, all before the factory runs.
There is no environment lookup, no default selection and no fallback: a
refusal at any stage leaves nothing registered or active from that call.

Lifecycle hooks, published here, run only when the host calls
:meth:`PluginRegistry.activate` or a deactivate method — never on their
own, and never inside a handler or transaction:

- The factory builds the handle from the host's activation config. The
  optional ``on_activate`` hook then runs with that handle, before the
  plugin is exposed as active. If the hook raises, the registry calls
  ``on_deactivate`` exactly once to clean up the handle the factory
  built (a cleanup failure never masks the activation refusal), exposes
  nothing, and keeps the registration so the host may retry. A factory
  that raises before returning a handle owns cleanup of its own partial
  construction: no handle exists for a hook to receive.
- ``on_deactivate`` runs when the host deactivates, or as the cleanup
  above. The registry withdraws the handle from the active set before
  the hook runs, so a teardown failure still leaves the plugin inactive
  and the hook is never run twice for one activation; the registration
  stays held for a fresh activation later. ``deactivate_all`` stops
  plugins in the reverse of their activation order, attempts every one
  even when a hook fails, and only then refuses, naming the failures.
- A hook receives the handle and a :class:`PluginLifecycleContext`
  carrying exactly the plugin ID, plugin version, plugin API version and
  the phase (``"activate"`` or ``"deactivate"``). It never receives the
  activation config, a grant, a unit of work or any write capability.
- Repetition never repeats lifecycle side effects: activating an active
  plugin refuses before the factory runs, and deactivating an inactive
  one refuses before any hook runs. A business outcome the host already
  obtained — including a committed result — stands exactly as it was,
  whatever teardown does afterwards; a teardown failure is reported as
  its own refusal, never folded into that outcome.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from importlib.metadata import entry_points
from types import MappingProxyType
from typing import Protocol, cast

#: Entry-point group a distribution uses to publish a plugin descriptor.
PLUGIN_ENTRY_POINT_GROUP = "codology.plugins.v1"

_PLUGIN_ID = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)*$")
_DISTRIBUTION_SEPARATORS = re.compile(r"[-_.]+")


class PluginRegistryError(ValueError):
    """A plugin registration, selection or activation was refused."""


class InvalidPluginDescriptor(PluginRegistryError):
    """A plugin descriptor (declared or loaded) is malformed."""


class InvalidPluginSelection(PluginRegistryError):
    """A host allowlist selection or registry argument is malformed."""


class DuplicatePluginId(PluginRegistryError):
    """A plugin ID is already registered or matches more than one candidate."""


class IncompatiblePlugin(PluginRegistryError):
    """A plugin targets an unsupported plugin API or disagrees with its selection."""


class PluginNotRegistered(PluginRegistryError):
    """Activation was requested for a plugin this registry does not hold."""


class PluginNotAllowed(PluginRegistryError):
    """A plugin is not allowlisted, or its version pin does not match."""


class PluginNotInstalled(PluginRegistryError):
    """No installed distribution provides an allowlisted plugin ID."""


class PluginAlreadyActive(PluginRegistryError):
    """A plugin is already active; its factory is not called again."""


class PluginLoadRefused(PluginRegistryError):
    """The selected installed candidate could not be loaded."""


class PluginActivationRefused(PluginRegistryError):
    """A plugin factory refused to build a handle for this activation."""


class PluginNotActive(PluginRegistryError):
    """Deactivation was requested for a plugin that is not active."""


class PluginDeactivationRefused(PluginRegistryError):
    """A plugin deactivation hook refused; the plugin is inactive regardless."""


def _plugin_id(value: object, error: type[PluginRegistryError]) -> str:
    if not isinstance(value, str) or not _PLUGIN_ID.fullmatch(value):
        raise error(f"plugin_id must be a dotted identifier-like name; got {value!r}.")
    return value


def _version_text(value: object, label: str, error: type[PluginRegistryError]) -> str:
    if not isinstance(value, str) or not value.strip():
        raise error(f"{label} must be a non-empty string.")
    return value.strip()


def _distribution_name(value: object) -> str:
    text = _version_text(value, "distribution", InvalidPluginSelection)
    return _DISTRIBUTION_SEPARATORS.sub("-", text).lower()


#: Builds the activated handle from the host's explicit activation config.
PluginFactory = Callable[[Mapping[str, object]], object]


@dataclass(frozen=True, slots=True)
class PluginLifecycleContext:
    """The non-sensitive facts a lifecycle hook may observe about its plugin.

    Exactly the plugin ID, the plugin version, the plugin API version and
    the hook phase — nothing else. In particular a hook never receives the
    host's activation config, a grant, a unit of work or any capability to
    write business data.
    """

    plugin_id: str
    version: str
    api_version: str
    phase: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", _plugin_id(self.plugin_id, PluginRegistryError))
        object.__setattr__(
            self, "version", _version_text(self.version, "version", PluginRegistryError)
        )
        object.__setattr__(
            self,
            "api_version",
            _version_text(self.api_version, "api_version", PluginRegistryError),
        )
        if self.phase not in ("activate", "deactivate"):
            raise PluginRegistryError(
                f"lifecycle phase must be 'activate' or 'deactivate'; got {self.phase!r}."
            )


def _lifecycle_context(descriptor: PluginDescriptor, phase: str) -> PluginLifecycleContext:
    return PluginLifecycleContext(
        descriptor.plugin_id, descriptor.version, descriptor.api_version, phase
    )


#: Runs with the factory-built handle after construction, before exposure.
PluginActivateHook = Callable[[object, PluginLifecycleContext], None]

#: Runs on host deactivation, and once to clean up a failed activation hook.
PluginDeactivateHook = Callable[[object, PluginLifecycleContext], None]


@dataclass(frozen=True, slots=True)
class PluginDescriptor:
    """One plugin candidate's identity, compatibility claim and factory.

    ``version`` is the plugin's own version, pinned exactly by a host
    selection. ``api_version`` names the plugin API the candidate targets;
    the registry refuses it unless the host declared support for that exact
    version. The factory runs only on explicit activation, with the host's
    activation config, and must return the handle activation exposes. The
    optional lifecycle hooks run only through the registry, in the order
    and with the cleanup the module docstring publishes; either may be
    omitted, in which case activation is exactly the factory's return.
    """

    plugin_id: str
    version: str
    api_version: str
    factory: PluginFactory
    on_activate: PluginActivateHook | None = None
    on_deactivate: PluginDeactivateHook | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", _plugin_id(self.plugin_id, InvalidPluginDescriptor))
        object.__setattr__(
            self, "version", _version_text(self.version, "version", InvalidPluginDescriptor)
        )
        object.__setattr__(
            self,
            "api_version",
            _version_text(self.api_version, "api_version", InvalidPluginDescriptor),
        )
        if not callable(cast(object, self.factory)):
            raise InvalidPluginDescriptor("a plugin descriptor needs a callable factory.")
        if self.on_activate is not None and not callable(cast(object, self.on_activate)):
            raise InvalidPluginDescriptor("on_activate must be callable or omitted.")
        if self.on_deactivate is not None and not callable(cast(object, self.on_deactivate)):
            raise InvalidPluginDescriptor("on_deactivate must be callable or omitted.")


@dataclass(frozen=True, slots=True)
class PluginSelection:
    """One host allowlist entry: the exact plugin the host permits.

    ``version`` pins the plugin version exactly; there is no version
    specifier language and no "compatible enough" upgrade. ``distribution``
    pins the installed distribution by normalized name for the metadata
    path; leave it unset for a plugin the host registers directly from its
    own import.
    """

    plugin_id: str
    version: str
    distribution: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", _plugin_id(self.plugin_id, InvalidPluginSelection))
        object.__setattr__(
            self, "version", _version_text(self.version, "version", InvalidPluginSelection)
        )
        if self.distribution is not None:
            object.__setattr__(self, "distribution", _distribution_name(self.distribution))


class _CandidateDistribution(Protocol):
    """The distribution facts the installed path reads from metadata."""

    @property
    def name(self) -> str: ...

    @property
    def version(self) -> str: ...


class _InstalledCandidate(Protocol):
    """One entry point as the installed path consumes it, before loading."""

    @property
    def name(self) -> str: ...

    @property
    def dist(self) -> _CandidateDistribution | None: ...

    def load(self) -> object:
        """Import the candidate and return its entry-point object."""
        ...


def _installed_candidates() -> tuple[_InstalledCandidate, ...]:
    return tuple(
        cast(_InstalledCandidate, candidate)
        for candidate in entry_points(group=PLUGIN_ENTRY_POINT_GROUP)
    )


class PluginRegistry:
    """The host's single registration point for plugin candidates.

    Construction declares the plugin API versions the host supports and
    the allowlist of selections the host permits. The registry holds
    descriptors without running them; activation is an explicit host act
    per plugin, and a failed activation exposes no handle.
    """

    def __init__(
        self,
        *,
        supported_api_versions: Iterable[str],
        selections: Iterable[PluginSelection] = (),
    ) -> None:
        supported = frozenset(
            _version_text(value, "supported_api_versions", InvalidPluginSelection)
            for value in supported_api_versions
        )
        if not supported:
            raise InvalidPluginSelection(
                "a plugin registry needs at least one supported plugin API version."
            )
        self._supported_api_versions = supported
        self._selections: dict[str, PluginSelection] = {}
        for selection in selections:
            if not isinstance(cast(object, selection), PluginSelection):
                raise InvalidPluginSelection("selections must be PluginSelection instances.")
            if selection.plugin_id in self._selections:
                raise InvalidPluginSelection(
                    f"plugin {selection.plugin_id!r} is allowlisted twice."
                )
            self._selections[selection.plugin_id] = selection
        self._descriptors: dict[str, PluginDescriptor] = {}
        self._active: dict[str, object] = {}

    @property
    def registered_ids(self) -> tuple[str, ...]:
        """The plugin IDs holding a descriptor, in registration order."""
        return tuple(self._descriptors)

    @property
    def active_ids(self) -> tuple[str, ...]:
        """The plugin IDs with an activated handle, in activation order."""
        return tuple(self._active)

    def _check_compatible(self, descriptor: PluginDescriptor) -> None:
        if descriptor.api_version not in self._supported_api_versions:
            raise IncompatiblePlugin(
                f"plugin {descriptor.plugin_id!r} targets plugin API "
                f"{descriptor.api_version!r}; this host supports: "
                + ", ".join(sorted(self._supported_api_versions))
                + "."
            )

    def register(self, descriptor: PluginDescriptor) -> None:
        """Hold a host-imported descriptor without running its factory.

        A duplicate ID or an unsupported plugin API refuses here, before
        any factory call, and leaves an existing registration untouched.
        Registration alone neither allowlists nor activates the plugin.
        """
        if not isinstance(cast(object, descriptor), PluginDescriptor):
            raise InvalidPluginDescriptor("register needs a PluginDescriptor.")
        if descriptor.plugin_id in self._descriptors:
            raise DuplicatePluginId(f"plugin {descriptor.plugin_id!r} is already registered.")
        self._check_compatible(descriptor)
        self._descriptors[descriptor.plugin_id] = descriptor

    def register_installed(
        self,
        *,
        candidates: Iterable[_InstalledCandidate] | None = None,
    ) -> tuple[str, ...]:
        """Register allowlisted plugins from installed package metadata.

        Only selections that pin a distribution take part. Matching reads
        entry-point names and distribution name/version metadata only;
        unselected candidates are never loaded. Every matching candidate
        is resolved and loaded before any descriptor is registered, so a
        missing, mismatched or unloadable selection registers nothing.
        Loading a candidate is not activation: factories still run only
        on :meth:`activate`.
        """
        available = _installed_candidates() if candidates is None else tuple(candidates)
        pinned = [
            selection
            for selection in self._selections.values()
            if selection.distribution is not None
        ]
        chosen: list[tuple[PluginSelection, _InstalledCandidate]] = []
        for selection in pinned:
            if selection.plugin_id in self._descriptors:
                raise DuplicatePluginId(f"plugin {selection.plugin_id!r} is already registered.")
            named = [candidate for candidate in available if candidate.name == selection.plugin_id]
            matching = [
                candidate
                for candidate in named
                if candidate.dist is not None
                and _distribution_name(candidate.dist.name) == selection.distribution
                and candidate.dist.version.strip() == selection.version
            ]
            if len(matching) > 1:
                raise DuplicatePluginId(
                    f"plugin {selection.plugin_id!r} is provided by more than one "
                    "installed distribution; the host must pin exactly one."
                )
            if not matching:
                if named:
                    raise PluginNotAllowed(
                        f"plugin {selection.plugin_id!r} is installed but its distribution "
                        f"or version does not match the host selection "
                        f"({selection.distribution!r}=={selection.version!r})."
                    )
                raise PluginNotInstalled(
                    f"no installed distribution provides plugin {selection.plugin_id!r}."
                )
            chosen.append((selection, matching[0]))
        loaded: list[PluginDescriptor] = []
        for selection, candidate in chosen:
            try:
                target = candidate.load()
            except Exception:
                raise PluginLoadRefused(
                    f"selected plugin {selection.plugin_id!r} could not be loaded."
                ) from None
            if not isinstance(target, PluginDescriptor):
                raise InvalidPluginDescriptor(
                    f"installed plugin {selection.plugin_id!r} did not publish a PluginDescriptor."
                )
            if target.plugin_id != selection.plugin_id or target.version != selection.version:
                raise IncompatiblePlugin(
                    f"installed plugin {selection.plugin_id!r} publishes "
                    f"{target.plugin_id!r}@{target.version!r}, which disagrees with "
                    f"the host selection {selection.plugin_id!r}@{selection.version!r}."
                )
            self._check_compatible(target)
            loaded.append(target)
        for descriptor in loaded:
            self._descriptors[descriptor.plugin_id] = descriptor
        return tuple(descriptor.plugin_id for descriptor in loaded)

    def activate(
        self,
        plugin_id: str,
        config: Mapping[str, object] | None = None,
    ) -> object:
        """Activate one registered, allowlisted, compatible plugin.

        The factory runs exactly once here, with the host's config,
        followed by the descriptor's ``on_activate`` hook if it has one;
        the plugin is exposed as active only after both succeed. A
        factory that raises or returns no handle refuses the activation
        and exposes nothing. An ``on_activate`` hook that raises likewise
        refuses, after the registry runs ``on_deactivate`` once to clean
        up the handle the factory built. Either way the registration
        stays held so the host may retry with corrected config.
        Activating an already-active plugin refuses before the factory
        runs, so a repeated request never repeats lifecycle side effects.
        """
        descriptor = self._descriptors.get(plugin_id)
        if descriptor is None:
            raise PluginNotRegistered(f"plugin {plugin_id!r} is not registered.")
        selection = self._selections.get(plugin_id)
        if selection is None:
            raise PluginNotAllowed(f"plugin {plugin_id!r} is not on the host allowlist.")
        if selection.version != descriptor.version:
            raise PluginNotAllowed(
                f"plugin {plugin_id!r} is version {descriptor.version!r}; "
                f"the host selection pins {selection.version!r}."
            )
        self._check_compatible(descriptor)
        if plugin_id in self._active:
            raise PluginAlreadyActive(f"plugin {plugin_id!r} is already active.")
        try:
            handle = descriptor.factory(MappingProxyType(dict(config or {})))
        except Exception:
            raise PluginActivationRefused(
                f"plugin {plugin_id!r} refused to activate with this config."
            ) from None
        if handle is None:
            raise PluginActivationRefused(f"plugin {plugin_id!r} returned no handle on activation.")
        if descriptor.on_activate is not None:
            try:
                descriptor.on_activate(handle, _lifecycle_context(descriptor, "activate"))
            except Exception:
                if descriptor.on_deactivate is not None:
                    with contextlib.suppress(Exception):
                        descriptor.on_deactivate(
                            handle, _lifecycle_context(descriptor, "deactivate")
                        )
                raise PluginActivationRefused(
                    f"plugin {plugin_id!r} refused to activate with this config."
                ) from None
        self._active[plugin_id] = handle
        return handle

    def deactivate(self, plugin_id: str) -> None:
        """Deactivate one active plugin, withdrawing its route first.

        The handle leaves the active set before the ``on_deactivate``
        hook runs, so a hook that raises still leaves the plugin
        inactive, is reported as :class:`PluginDeactivationRefused`,
        and is never run a second time for that activation. The
        registration stays held; a later activation builds a fresh
        handle through the factory. Deactivating a plugin that is not
        active refuses before any hook runs.
        """
        descriptor = self._descriptors.get(plugin_id)
        if descriptor is None:
            raise PluginNotRegistered(f"plugin {plugin_id!r} is not registered.")
        if plugin_id not in self._active:
            raise PluginNotActive(f"plugin {plugin_id!r} is not active.")
        handle = self._active.pop(plugin_id)
        if descriptor.on_deactivate is not None:
            try:
                descriptor.on_deactivate(handle, _lifecycle_context(descriptor, "deactivate"))
            except Exception:
                raise PluginDeactivationRefused(
                    f"plugin {plugin_id!r} refused to deactivate cleanly; "
                    "it is inactive and its route is withdrawn."
                ) from None

    def deactivate_all(self) -> tuple[str, ...]:
        """Deactivate every active plugin in reverse activation order.

        Every plugin is attempted and withdrawn even when an earlier
        teardown hook fails; after all attempts, a failure refuses naming
        every plugin whose hook failed. Returns the plugin IDs in the
        order they were deactivated.
        """
        order = tuple(reversed(list(self._active)))
        failed: list[str] = []
        for plugin_id in order:
            try:
                self.deactivate(plugin_id)
            except PluginDeactivationRefused:
                failed.append(plugin_id)
        if failed:
            raise PluginDeactivationRefused(
                "plugins refused to deactivate cleanly: "
                + ", ".join(repr(plugin_id) for plugin_id in failed)
                + "; all are inactive and their routes are withdrawn."
            )
        return order

    def active(self, plugin_id: str) -> object | None:
        """Return the activated handle for a plugin, or ``None`` if inactive."""
        return self._active.get(plugin_id)

    def is_active(self, plugin_id: str) -> bool:
        """Whether explicit activation produced a handle for this plugin."""
        return plugin_id in self._active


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
