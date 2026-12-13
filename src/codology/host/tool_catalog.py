"""Host-selected tool catalog publication over session-bound toolsets.

The trusted parent builds a catalog from a host allowlist and the exact
definition pins it has configured for each allowlisted tool. Only catalogued
tools are published to a consumer and only catalogued tools are routed at
dispatch: the catalog registers its own filtered definitions with the child
channel and refuses every other tool name at its dispatch seam, without
touching the underlying toolset. A tool that is not allowlisted, or whose
configured pins do not exactly match the pins the underlying toolset was
built with, never appears in the catalog and gains no route through it; a pin
mismatch on an allowlisted tool refuses construction before anything is
published, so no partial catalog can be served.

A catalog grants nothing. Publication carries business input and opaque
handles only: schemas are deep-frozen copies that refuse authority-bearing
property names, and every catalogued callback still passes the underlying
toolset's live session, policy, operation and result-read gates. Refusals at
the catalog seam are one uniform reply that reveals neither whether a tool
exists outside the catalog nor any wiring or authority detail; configuration
and pin refusals are raised to the trusted parent at build time only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, NoReturn, cast, final

from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.business import QUERY_TOOL_NAME, RESOLVE_TOOL_NAME, HostReadToolset
from codology.host.invoke import INVOKE_TOOL_NAME, HostBusinessToolset, HostInvokeToolset
from codology.host.invoke_contract import InvokeContract
from codology.host.operator import HostToolset
from codology.host.preview import PREVIEW_TOOL_NAME, HostPreviewToolset
from codology.host.rpc import HostToolCall, HostToolDefinition, ToolReply
from codology.model.snapshot import DefinitionKey

__all__ = [
    "CatalogRefusalReason",
    "ToolCatalog",
    "ToolCatalogEntry",
    "ToolCatalogRefused",
]

CatalogRefusalReason = Literal["config", "pin", "schema"]

_TOOL_NAME = re.compile(r"[a-z][a-z0-9_-]*\Z")

#: Property-name fragments a published schema may never ask a consumer for.
#: Business input and opaque handles use neutral names (``*_handle``,
#: ``request_key``); anything naming an authority source is host wiring.
_FORBIDDEN_TOKENS = (
    "authority",
    "claim",
    "connection",
    "credential",
    "database",
    "grant",
    "password",
    "permission",
    "principal",
    "provider",
    "scope",
    "secret",
    "session",
    "sql",
    "storage",
    "subject",
    "tenant",
    "token",
)

_REFUSED_REPLY = ToolReply(("tool refused",), is_error=True)


class ToolCatalogRefused(Exception):
    """A uniform catalog refusal; ``reason`` belongs to the trusted parent only."""

    def __init__(self, reason: CatalogRefusalReason) -> None:
        super().__init__("tool catalog refused")
        self.reason = reason


def _refuse(reason: CatalogRefusalReason) -> NoReturn:
    raise ToolCatalogRefused(reason)


def _freeze(value: object) -> object:
    """Deep-freeze a JSON-shaped schema, refusing any non-JSON value."""
    if isinstance(value, Mapping):
        frozen: dict[str, object] = {}
        for key, item in cast(Mapping[object, object], value).items():
            if not isinstance(key, str):
                raise ToolCatalogRefused("schema")
            frozen[key] = _freeze(item)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in cast(Sequence[object], value))
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ToolCatalogRefused("schema")


def _thaw(value: object) -> object:
    """Deep-copy a frozen schema back to plain JSON-shaped containers."""
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in cast(Mapping[str, object], value).items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in cast(Sequence[object], value)]
    return value


def _scan_keys(value: object) -> None:
    """Refuse any schema key that names an authority or wiring source."""
    if isinstance(value, Mapping):
        for key, item in cast(Mapping[str, object], value).items():
            lowered = key.lower()
            if any(token in lowered for token in _FORBIDDEN_TOKENS):
                raise ToolCatalogRefused("schema")
            _scan_keys(item)
    elif isinstance(value, (list, tuple)):
        for item in cast(Sequence[object], value):
            _scan_keys(item)


@dataclass(frozen=True, slots=True)
class ToolCatalogEntry:
    """One published tool: its frozen schema and exact configured pins."""

    name: str
    description: str
    parameters: Mapping[str, object]
    definitions: tuple[DefinitionKey, ...]

    def __post_init__(self) -> None:
        name = cast(object, self.name)
        if not isinstance(name, str) or _TOOL_NAME.fullmatch(name) is None:
            _refuse("config")
        description = cast(object, self.description)
        if not isinstance(description, str) or not description or len(description) > 1024:
            _refuse("config")
        if not isinstance(cast(object, self.parameters), Mapping):
            _refuse("schema")
        frozen = cast(Mapping[str, object], _freeze(self.parameters))
        _scan_keys(frozen)
        if frozen.get("type") != "object" or frozen.get("additionalProperties") is not False:
            _refuse("schema")
        properties = cast(object, frozen.get("properties"))
        if not isinstance(properties, Mapping) or not properties:
            _refuse("schema")
        definitions = tuple(self.definitions)
        if any(type(definition) is not DefinitionKey for definition in definitions) or len(
            set(definitions)
        ) != len(definitions):
            _refuse("pin")
        object.__setattr__(self, "parameters", frozen)
        object.__setattr__(self, "definitions", definitions)

    def publication(self) -> dict[str, object]:
        """Return a fresh JSON-shaped copy; mutating it cannot affect the catalog."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": cast(dict[str, object], _thaw(self.parameters)),
            "definitions": [
                {"identity": definition.identity, "version": definition.version}
                for definition in self.definitions
            ],
        }


def _checked_allowlist(allowlist: Sequence[str]) -> tuple[str, ...]:
    raw = cast(object, allowlist)
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        _refuse("config")
    names: list[str] = []
    for item in cast(Sequence[object], raw):
        if not isinstance(item, str) or not item or item != item.strip():
            _refuse("config")
        names.append(item)
    if not names or len(set(names)) != len(names):
        _refuse("config")
    return tuple(names)


def _checked_pins(
    pins: Mapping[str, Sequence[DefinitionKey]], allowlist: frozenset[str]
) -> dict[str, frozenset[DefinitionKey]]:
    raw = cast(object, pins)
    if not isinstance(raw, Mapping):
        _refuse("pin")
    configured: dict[str, frozenset[DefinitionKey]] = {}
    for name, values in cast(Mapping[object, object], raw).items():
        if not isinstance(name, str) or name not in allowlist:
            _refuse("pin")
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            _refuse("pin")
        keys: list[DefinitionKey] = []
        for item in cast(Sequence[object], values):
            if type(item) is not DefinitionKey:
                _refuse("pin")
            keys.append(item)
        if not keys or len(set(keys)) != len(keys):
            _refuse("pin")
        configured[name] = frozenset(keys)
    if frozenset(configured) != allowlist:
        _refuse("pin")
    return configured


def _sorted_pins(pins: frozenset[DefinitionKey]) -> tuple[DefinitionKey, ...]:
    return tuple(sorted(pins, key=lambda definition: (definition.identity, definition.version)))


def _contract_pins(contract: InvokeContract) -> tuple[DefinitionKey, ...]:
    pins: list[DefinitionKey] = [contract.action, contract.order, contract.budget]
    if contract.limit is not None:
        pins.append(contract.limit)
    return tuple(dict.fromkeys(pins))


def _invoke_pins(toolset: HostInvokeToolset) -> dict[str, tuple[DefinitionKey, ...]]:
    return {INVOKE_TOOL_NAME: _contract_pins(toolset.contract)}


def _derived_pins(toolset: HostToolset) -> dict[str, tuple[DefinitionKey, ...]] | None:
    """Return the exact pins derivable from a known toolset, or ``None``."""
    candidate = cast(object, toolset)
    if isinstance(candidate, HostBusinessToolset):
        exact = candidate.read_toolset.exact_definitions()
        derived: dict[str, tuple[DefinitionKey, ...]] = {
            QUERY_TOOL_NAME: exact,
            RESOLVE_TOOL_NAME: exact,
        }
        derived.update(_invoke_pins(candidate.invoke_toolset))
        preview = candidate.preview_toolset
        if preview is not None:
            derived[PREVIEW_TOOL_NAME] = _contract_pins(preview.contract)
        return derived
    if isinstance(candidate, HostReadToolset):
        exact = candidate.exact_definitions()
        return {QUERY_TOOL_NAME: exact, RESOLVE_TOOL_NAME: exact}
    if isinstance(candidate, HostInvokeToolset):
        return _invoke_pins(candidate)
    if isinstance(candidate, HostPreviewToolset):
        return {PREVIEW_TOOL_NAME: _contract_pins(candidate.contract)}
    return None


@final
class ToolCatalog:
    """The host-allowlisted tool surface published and routed as one seam.

    The catalog is itself a host toolset: an operator session registers
    exactly :meth:`definitions` with the child channel, binds through the
    catalog, and serves callbacks through :meth:`dispatch`, which routes
    only catalogued names to the underlying toolset.
    """

    def __init__(self, toolset: HostToolset, entries: Sequence[ToolCatalogEntry]) -> None:
        for attribute in ("definitions", "dispatch", "bind", "close"):
            if not callable(getattr(cast(object, toolset), attribute, None)):
                _refuse("config")
        declared_raw = cast(object, toolset.definitions())
        if isinstance(declared_raw, (str, bytes)) or not isinstance(declared_raw, Sequence):
            _refuse("config")
        declared: list[HostToolDefinition] = []
        for item in cast(Sequence[object], declared_raw):
            if not isinstance(item, HostToolDefinition):
                _refuse("config")
            declared.append(item)
        declared_names = [definition.name for definition in declared]
        if not declared or len(set(declared_names)) != len(declared_names):
            _refuse("config")
        selected = tuple(entries)
        if not selected or any(type(entry) is not ToolCatalogEntry for entry in selected):
            _refuse("config")
        selected_names = [entry.name for entry in selected]
        if len(set(selected_names)) != len(selected_names):
            _refuse("config")
        by_name = {definition.name: definition for definition in declared}
        for entry in selected:
            definition = by_name.get(entry.name)
            if definition is None:
                _refuse("config")
            if entry.description != definition.description or entry.parameters != _freeze(
                definition.parameters
            ):
                _refuse("config")
        derived = _derived_pins(toolset)
        if derived is not None:
            for entry in selected:
                actual = derived.get(entry.name)
                if actual is None or frozenset(entry.definitions) != frozenset(actual):
                    _refuse("pin")
        self._toolset = toolset
        self._entries = selected
        self._names = frozenset(selected_names)
        self._definitions = tuple(
            definition for definition in declared if definition.name in self._names
        )

    @classmethod
    def _build(
        cls,
        toolset: HostToolset,
        actual_pins: Mapping[str, tuple[DefinitionKey, ...]],
        *,
        allowlist: Sequence[str],
        pins: Mapping[str, Sequence[DefinitionKey]],
    ) -> ToolCatalog:
        allowed = _checked_allowlist(allowlist)
        configured = _checked_pins(pins, frozenset(allowed))
        for name in allowed:
            actual = actual_pins.get(name)
            if actual is None:
                _refuse("config")
            if configured[name] != frozenset(actual):
                _refuse("pin")
        allowed_set = frozenset(allowed)
        entries = tuple(
            ToolCatalogEntry(
                definition.name,
                definition.description,
                definition.parameters,
                _sorted_pins(configured[definition.name]),
            )
            for definition in toolset.definitions()
            if definition.name in allowed_set
        )
        return cls(toolset, entries)

    @classmethod
    def for_read(
        cls,
        toolset: HostReadToolset,
        *,
        allowlist: Sequence[str],
        pins: Mapping[str, Sequence[DefinitionKey]],
    ) -> ToolCatalog:
        """Build a catalog over a read toolset, pinning every read resource."""
        if not isinstance(cast(object, toolset), HostReadToolset):
            raise TypeError("a read toolset is required.")
        return cls._build(toolset, _derived_pins(toolset) or {}, allowlist=allowlist, pins=pins)

    @classmethod
    def for_invoke(
        cls,
        toolset: HostInvokeToolset,
        *,
        allowlist: Sequence[str],
        pins: Mapping[str, Sequence[DefinitionKey]],
    ) -> ToolCatalog:
        """Build a catalog over an invoke toolset, pinning its contract keys."""
        if not isinstance(cast(object, toolset), HostInvokeToolset):
            raise TypeError("an invoke toolset is required.")
        return cls._build(toolset, _invoke_pins(toolset), allowlist=allowlist, pins=pins)

    @classmethod
    def for_preview(
        cls,
        toolset: HostPreviewToolset,
        *,
        allowlist: Sequence[str],
        pins: Mapping[str, Sequence[DefinitionKey]],
    ) -> ToolCatalog:
        """Build a catalog over a preview toolset, pinning its contract keys."""
        if not isinstance(cast(object, toolset), HostPreviewToolset):
            raise TypeError("a preview toolset is required.")
        return cls._build(toolset, _derived_pins(toolset) or {}, allowlist=allowlist, pins=pins)

    @classmethod
    def for_business(
        cls,
        toolset: HostBusinessToolset,
        *,
        allowlist: Sequence[str],
        pins: Mapping[str, Sequence[DefinitionKey]],
    ) -> ToolCatalog:
        """Build a catalog over the paired read and invoke surface."""
        if not isinstance(cast(object, toolset), HostBusinessToolset):
            raise TypeError("a business toolset is required.")
        return cls._build(toolset, _derived_pins(toolset) or {}, allowlist=allowlist, pins=pins)

    @property
    def toolset(self) -> HostToolset:
        """The underlying host-selected toolset this catalog fronts."""
        return self._toolset

    @property
    def entries(self) -> tuple[ToolCatalogEntry, ...]:
        """The published entries, in underlying declaration order."""
        return self._entries

    @property
    def names(self) -> tuple[str, ...]:
        """The catalogued tool names, in underlying declaration order."""
        return tuple(definition.name for definition in self._definitions)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._names

    def definitions(self) -> tuple[HostToolDefinition, ...]:
        """The exact catalogued surface registered with the child channel."""
        return self._definitions

    def publication(self) -> tuple[dict[str, object], ...]:
        """Return fresh JSON-shaped copies of every catalogued entry."""
        return tuple(entry.publication() for entry in self._entries)

    def bind(
        self,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        policy: HostPolicyAuthority,
    ) -> None:
        """Bind the underlying toolset to the live session and channel."""
        self._toolset.bind(ticket, child=child, channel=channel, policy=policy)

    def dispatch(self, call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        """Route only catalogued names; every other name gets the uniform refusal."""
        if not isinstance(cast(object, call), HostToolCall):
            return _REFUSED_REPLY
        name = cast(object, call.tool_name)
        if not isinstance(name, str) or name not in self._names:
            return _REFUSED_REPLY
        return self._toolset.dispatch(call, grants)

    def close(self) -> None:
        """Release the underlying toolset; repeated close is harmless."""
        self._toolset.close()
