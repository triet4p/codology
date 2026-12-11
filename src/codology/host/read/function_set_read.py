"""Read-only whole-set execution for one declared Function dependency.

The host binds one exported Function to one exact Composition pin and to the
same pinned query/admission/execution path used by a direct Python consumer.
A handler receives only typed pages; it never receives a grant, provider,
connection, SQL, member inventory or raw adapter result. Entry checks the
live ``Function.invoke`` decision and the declared dependency's member reads
before the handler runs, and every page re-runs the pinned read gate.

A Function continuation is a second opaque envelope around the pinned query's
cursor. It carries the exact Function and Composition keys, so a direct query
cursor cannot be replayed through a Function and a Function cursor cannot be
replayed through another Function or a direct query.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from json import dumps, loads
from typing import Literal, cast, final

from codology.errors import CodologyError
from codology.host.read.authority import HostReadAuthority, HostReadSnapshot
from codology.host.read.set_read_gate import SetReadHost
from codology.host.read.set_read_query import PinnedSetReadQuery, SetReadPage
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import (
    ReadClosureCatalog,
    ResolvedReadClosure,
    resolve_read_closure,
)
from codology.model.snapshot import DefinitionKey
from codology.read.function_read import FunctionReadObserver, FunctionReadRejected
from codology.read.query import Principal, QueryRow, issued_provenance
from codology.read.schema import FieldValueRejected
from codology.read.set_read_contract import (
    SetReadDeployment,
    SetReadProvider,
    SetReadRequest,
)

_CURSOR_KEY = secrets.token_bytes(32)
_CURSOR_VERSION = 1
_MAX_CURSOR_LENGTH = 8192
_PAGE_REVISION = "function-set-page/1"
_DENIED = "the function set read is not available under current authority."


def _document(value: object) -> str:
    return dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _text(value: object, label: str, maximum: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise TypeError(f"{label} must be a bounded non-empty string.")
    return value


def _key(value: object, label: str) -> DefinitionKey:
    if type(value) is not DefinitionKey:
        raise TypeError(f"{label} must be a version-explicit DefinitionKey.")
    return value


class FunctionSetReadDenied(FunctionReadRejected):
    """A Function whole-set read failed a closed, live gate."""


@dataclass(frozen=True, slots=True)
class FunctionSetPage:
    """A complete typed page, its filtered count and Function-bound cursor."""

    rows: tuple[QueryRow[object], ...]
    count: int | None
    next_cursor: str | None
    admission: str
    dependency: DefinitionKey

    def __post_init__(self) -> None:
        rows = tuple(self.rows)
        if any(type(row) is not QueryRow for row in rows):
            raise TypeError("a Function page needs engine-issued typed rows.")
        if self.count is not None and (
            type(self.count) is not int or isinstance(self.count, bool) or self.count < 0
        ):
            raise TypeError("a Function page count must be a non-negative integer or None.")
        if self.next_cursor is not None:
            _text(self.next_cursor, "next cursor", _MAX_CURSOR_LENGTH)
        _text(self.admission, "admission")
        _key(self.dependency, "dependency")
        object.__setattr__(self, "rows", rows)


@dataclass(frozen=True, slots=True)
class FunctionPageContract:
    """The host-pinned result shape of one Function whole-set read."""

    definition: DefinitionKey
    projection: tuple[str, ...]
    members: tuple[DefinitionKey, ...]
    count_requested: bool
    revision: str = _PAGE_REVISION

    def __post_init__(self) -> None:
        _key(self.definition, "definition")
        projection = tuple(self.projection)
        if not projection or any(not _text(name, "projection field") for name in projection):
            raise TypeError("a Function page contract needs named projection fields.")
        if len(set(projection)) != len(projection):
            raise TypeError("projection fields must be distinct.")
        members = tuple(_key(item, "member") for item in self.members)
        if not members or len(set(members)) != len(members):
            raise TypeError("a Function page contract needs distinct concrete members.")
        if type(self.count_requested) is not bool:
            raise TypeError("count_requested must be a boolean.")
        if self.revision != _PAGE_REVISION:
            raise TypeError("the Function page contract revision is not supported.")
        object.__setattr__(self, "projection", projection)
        object.__setattr__(self, "members", members)

    def validate(
        self,
        value: object,
        principal: Principal,
        issued: frozenset[str],
        message: str,
    ) -> FunctionSetPage:
        """Accept only a page this call actually issued through the gate."""
        if type(value) is not FunctionSetPage or value.admission not in issued:
            raise FieldValueRejected(message)
        if value.dependency != self.definition:
            raise FieldValueRejected(message)
        if value.count is None and self.count_requested:
            raise FieldValueRejected(message)
        if value.count is not None and not self.count_requested:
            raise FieldValueRejected(message)
        for row in value.rows:
            if (
                type(row) is not QueryRow
                or row.definition not in self.members
                or not row.key
                or type(row.instance_version) is not int
                or isinstance(row.instance_version, bool)
                or row.instance_version < 0
                or frozenset(row.values) != frozenset(self.projection)
            ):
                raise FieldValueRejected(message)
            ref = row.as_ref()
            seal = issued_provenance(ref)
            if (
                ref.definition != row.definition
                or ref.key != row.key
                or ref.instance_version != row.instance_version
                or seal is None
                or seal.tenant != principal.tenant
            ):
                raise FieldValueRejected(message)
        return value


@dataclass(frozen=True, slots=True)
class FunctionSetEntitlement:
    """One fresh host decision for the entry and its declared dependency."""

    principal: Principal
    members: tuple[DefinitionKey, ...]


def _member_key(item: object) -> DefinitionKey:
    loaded = getattr(item, "definition", None)
    identity = getattr(loaded, "identity", None)
    version = getattr(loaded, "version", None)
    if not isinstance(identity, str) or not identity or not isinstance(version, str) or not version:
        raise FunctionSetReadDenied()
    return DefinitionKey(identity, version)


def _issue_function_cursor(function: DefinitionKey, dependency: DefinitionKey, inner: str) -> str:
    payload = [
        _CURSOR_VERSION,
        [function.identity, function.version],
        [dependency.identity, dependency.version],
        inner,
    ]
    signature = hmac.new(
        _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    token = (
        base64.urlsafe_b64encode(_document([payload, signature]).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    if len(token) > _MAX_CURSOR_LENGTH:
        raise FunctionSetReadDenied()
    return token


def _read_function_cursor(
    cursor: object, function: DefinitionKey, dependency: DefinitionKey
) -> str:
    try:
        text = _text(cursor, "cursor", _MAX_CURSOR_LENGTH)
        decoded = loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        if not isinstance(decoded, list) or len(cast(list[object], decoded)) != 2:
            raise FunctionSetReadDenied()
        payload, signature = cast(list[object], decoded)
        expected = hmac.new(
            _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise FunctionSetReadDenied()
        if not isinstance(payload, list) or len(cast(list[object], payload)) != 4:
            raise FunctionSetReadDenied()
        version, function_key, dependency_key, inner = cast(list[object], payload)
        if version != _CURSOR_VERSION:
            raise FunctionSetReadDenied()
        if function_key != [function.identity, function.version]:
            raise FunctionSetReadDenied()
        if dependency_key != [dependency.identity, dependency.version]:
            raise FunctionSetReadDenied()
        checked = _text(inner, "inner cursor", _MAX_CURSOR_LENGTH)
    except FunctionSetReadDenied:
        raise
    except (binascii.Error, ValueError, TypeError, UnicodeDecodeError):
        raise FunctionSetReadDenied() from None
    return checked


@final
class FunctionSetReads:
    """Host-owned wiring for one Function's exact Composition set read."""

    __slots__ = (
        "_host",
        "_function",
        "_dependency",
        "_permission",
        "_function_reference",
        "_set_reference",
        "_catalog",
        "_deployments",
        "_deployment",
        "_provider",
        "_page",
        "_observer",
        "_query",
    )

    def __init__(
        self,
        *,
        host: SetReadHost,
        function: DefinitionKey,
        dependency: DefinitionKey,
        permission: str,
        function_reference: str,
        set_reference: str,
        catalog: ReadClosureCatalog,
        deployments: LinkedDeclarations | Sequence[LinkedDeclarations],
        deployment: SetReadDeployment,
        provider: SetReadProvider,
        page: FunctionPageContract,
        observer: FunctionReadObserver | None = None,
    ) -> None:
        if not isinstance(cast(object, host), SetReadHost):
            raise TypeError("host must be a bound SetReadHost.")
        if not callable(getattr(catalog, "find", None)):
            raise TypeError("catalog must implement the trusted read-closure lookup.")
        raw = cast(object, deployments)
        if isinstance(raw, LinkedDeclarations):
            checked_deployments = (raw,)
        elif isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
            raise TypeError("deployments must hold linked deployments.")
        else:
            checked_deployments = tuple(cast(Sequence[object], raw))
        if not checked_deployments or any(
            not isinstance(item, LinkedDeclarations) for item in checked_deployments
        ):
            raise TypeError("deployments must hold at least one linked deployment.")
        if not isinstance(cast(object, deployment), SetReadDeployment):
            raise TypeError("deployment must be a SetReadDeployment.")
        if not callable(getattr(provider, "fetch", None)):
            raise TypeError("provider must implement the whole-set read port.")
        if not isinstance(cast(object, page), FunctionPageContract):
            raise TypeError("page must be a FunctionPageContract.")
        if page.definition != dependency:
            raise TypeError("the page contract must name the declared dependency.")
        if observer is not None and (
            not callable(getattr(observer, "session_opened", None))
            or not callable(getattr(observer, "session_closed", None))
        ):
            raise TypeError("observer must observe Function read sessions.")
        self._host = host
        self._function = _key(function, "function")
        self._dependency = _key(dependency, "dependency")
        self._permission = _text(permission, "permission")
        self._function_reference = _text(function_reference, "function reference")
        self._set_reference = _text(set_reference, "set reference")
        self._catalog = catalog
        self._deployments = cast(tuple[LinkedDeclarations, ...], checked_deployments)
        self._deployment = deployment
        self._provider = provider
        self._page = page
        self._observer = observer
        self._query = PinnedSetReadQuery(
            host=host,
            reference=self._set_reference,
            expected_root=self._dependency,
            catalog=catalog,
            deployments=self._deployments,
            deployment=deployment,
            provider=provider,
        )

    @property
    def function(self) -> DefinitionKey:
        return self._function

    @property
    def dependency(self) -> DefinitionKey:
        return self._dependency

    @property
    def permission(self) -> str:
        return self._permission

    @property
    def host(self) -> SetReadHost:
        return self._host

    @property
    def authority(self) -> HostReadAuthority:
        return self._host.authority

    @property
    def page_contract(self) -> FunctionPageContract:
        return self._page

    def _resolve_closures(self) -> tuple[ResolvedReadClosure, ResolvedReadClosure]:
        try:
            function_closure = resolve_read_closure(
                self._function_reference,
                self._function,
                self._catalog,
                self._deployments,
            )
            set_closure = resolve_read_closure(
                self._set_reference,
                self._dependency,
                self._catalog,
                self._deployments,
            )
            set_root = set_closure.manifest.root
            dependency = function_closure.manifest.compositions
            if set_root.kind != "Composition" or (
                len(dependency) != 1
                or dependency[0].key != self._dependency
                or set_root.key != self._dependency
                or dependency[0].digest != set_root.digest
            ):
                raise FunctionSetReadDenied()
            if (
                function_closure.manifest.contract != set_closure.manifest.contract
                or {(entry.key, entry.digest) for entry in function_closure.manifest.interfaces}
                != {(entry.key, entry.digest) for entry in set_closure.manifest.interfaces}
                or {(entry.key, entry.digest) for entry in function_closure.manifest.members}
                != {(entry.key, entry.digest) for entry in set_closure.manifest.members}
            ):
                raise FunctionSetReadDenied()
        except FunctionSetReadDenied:
            raise
        except Exception:
            raise FunctionSetReadDenied() from None
        return function_closure, set_closure

    def _entitlement(
        self, snapshot: HostReadSnapshot, members: Sequence[DefinitionKey]
    ) -> FunctionSetEntitlement | None:
        grant = snapshot.function_grant(self._function)
        if grant is None or grant.permission != self._permission:
            return None
        keys = tuple(members)
        principal = snapshot.principal(keys, extra_permissions=(grant.permission,))
        if principal is None or self._permission not in principal.permissions:
            return None
        return FunctionSetEntitlement(principal, keys)

    def principal(self, snapshot: HostReadSnapshot) -> Principal | None:
        """Derive the call principal from one fresh host snapshot."""
        if not isinstance(cast(object, snapshot), HostReadSnapshot):
            return None
        try:
            _, set_closure = self._resolve_closures()
            entitlement = self._entitlement(
                snapshot, tuple(_member_key(item) for item in set_closure.members)
            )
        except Exception:
            return None
        return None if entitlement is None else entitlement.principal

    def prepare(self, function: DefinitionKey, permission: str) -> FunctionSetEntitlement:
        """Prove exact pins and live invoke/dependency authority before a handler."""
        if function != self._function or permission != self._permission:
            raise FunctionSetReadDenied()
        try:
            _, set_closure = self._resolve_closures()
            snapshot = self._host.snapshot({})
            entitlement = self._entitlement(
                snapshot, tuple(_member_key(item) for item in set_closure.members)
            )
        except FunctionSetReadDenied:
            raise
        except Exception:
            raise FunctionSetReadDenied() from None
        if entitlement is None:
            raise FunctionSetReadDenied()
        return entitlement


@final
class FunctionSetReadSession:
    """One open, dependency-scoped whole-set reader for one Function call."""

    __slots__ = (
        "_reads",
        "_principal",
        "_members",
        "_permission",
        "_function",
        "_dependency",
        "_closed",
        "_issued",
    )

    def __init__(
        self,
        reads: FunctionSetReads,
        principal: Principal,
        entitlement: FunctionSetEntitlement,
        *,
        function: DefinitionKey,
        dependency: DefinitionKey,
    ) -> None:
        if not isinstance(cast(object, reads), FunctionSetReads):
            raise TypeError("a Function set session needs FunctionSetReads.")
        if not isinstance(cast(object, principal), Principal):
            raise TypeError("a Function set session needs a Principal.")
        if principal != entitlement.principal or function != reads.function:
            raise FunctionSetReadDenied()
        if dependency != reads.dependency:
            raise FunctionSetReadDenied()
        self._reads = reads
        self._principal = principal
        self._members = entitlement.members
        self._permission = reads.permission
        self._function = function
        self._dependency = dependency
        self._closed = False
        self._issued: set[str] = set()
        observer = reads._observer  # pyright: ignore[reportPrivateUsage]
        if observer is not None:
            with suppress(Exception):
                observer.session_opened(function)

    @property
    def issued(self) -> frozenset[str]:
        return frozenset(self._issued)

    def close(self, outcome: Literal["completed", "error", "cancelled"] = "completed") -> None:
        """Close once; a second close never repeats observation."""
        if self._closed:
            return
        self._closed = True
        observer = self._reads._observer  # pyright: ignore[reportPrivateUsage]
        if observer is not None:
            with suppress(Exception):
                observer.session_closed(self._function, outcome)

    def read_set(self, request: object) -> FunctionSetPage:
        """Run one normalized whole-set request through the pinned public gate."""
        if self._closed or type(request) is not SetReadRequest:
            raise FunctionSetReadDenied()
        typed = request
        try:
            current = self._reads.prepare(self._function, self._permission)
        except FunctionSetReadDenied:
            raise
        except Exception:
            raise FunctionSetReadDenied() from None
        if current.principal != self._principal or current.members != self._members:
            raise FunctionSetReadDenied()
        inner: str | None = None
        if typed.cursor is not None:
            inner = _read_function_cursor(typed.cursor, self._function, self._dependency)
            typed = replace(typed, cursor=inner)
        try:
            page = self._reads._query.query(typed)  # pyright: ignore[reportPrivateUsage]
        except CodologyError:
            raise FunctionSetReadDenied() from None
        except Exception:
            raise FunctionSetReadDenied() from None
        if type(page) is not SetReadPage:
            raise FunctionSetReadDenied()
        next_cursor: str | None = None
        if page.next_cursor is not None:
            next_cursor = _issue_function_cursor(self._function, self._dependency, page.next_cursor)
        try:
            result = FunctionSetPage(
                page.rows,
                page.count,
                next_cursor,
                page.admission,
                self._dependency,
            )
        except (TypeError, ValueError):
            raise FunctionSetReadDenied() from None
        self._issued.add(result.admission)
        return result


__all__ = [
    "FunctionPageContract",
    "FunctionSetEntitlement",
    "FunctionSetPage",
    "FunctionSetReadDenied",
    "FunctionSetReadSession",
    "FunctionSetReads",
]
