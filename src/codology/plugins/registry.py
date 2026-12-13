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
"""

from __future__ import annotations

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
class PluginDescriptor:
    """One plugin candidate's identity, compatibility claim and factory.

    ``version`` is the plugin's own version, pinned exactly by a host
    selection. ``api_version`` names the plugin API the candidate targets;
    the registry refuses it unless the host declared support for that exact
    version. The factory runs only on explicit activation, with the host's
    activation config, and must return the handle activation exposes.
    """

    plugin_id: str
    version: str
    api_version: str
    factory: PluginFactory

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

        The factory runs exactly once here, with the host's config. A
        factory that raises or returns no handle refuses the activation
        and exposes nothing; the registration stays held so the host may
        retry with corrected config.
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
        self._active[plugin_id] = handle
        return handle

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
    "PluginActivationRefused",
    "PluginAlreadyActive",
    "PluginDescriptor",
    "PluginFactory",
    "PluginLoadRefused",
    "PluginNotAllowed",
    "PluginNotInstalled",
    "PluginNotRegistered",
    "PluginRegistry",
    "PluginRegistryError",
    "PluginSelection",
]
