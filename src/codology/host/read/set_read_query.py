"""Host-issued pinned whole-set query with integrity-bound continuation.

The host constructs one query surface from a trusted pin reference, the exact
root it expects, the host catalog and linked deployments, one fixed deployment
and one trusted provider. A consumer receives only this surface: it cannot
supply a grant, provider, tenant, principal or SQL statement.

Every call re-resolves the named pin, re-admits the whole exact member set
against a fresh authority snapshot and only then reaches the provider. A
continuation also has to present an integrity-checked cursor whose scope binds
the exact closure, interface, members, principal, tenant, grants, policies,
query shape and per-member mapping, comparator and capabilities. A refused
cursor never reaches business fetch, and a provider result is returned only
when it is a complete authorized page.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from json import dumps, loads
from typing import cast, final

from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import (
    ReadClosureCatalog,
    ResolvedReadClosure,
    resolve_read_closure,
)
from codology.model.snapshot import DefinitionKey
from codology.read.query import QueryPage, QueryRow, _canonical_predicate
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetReadDeployment,
    SetReadProvider,
    SetReadRequest,
)
from codology.host.read.set_read_gate import SetReadHost, admit_set_read

_CURSOR_KEY = secrets.token_bytes(32)
_CURSOR_VERSION = 1
_MAX_REFERENCE_LENGTH = 256
_MAX_CURSOR_LENGTH = 4096


def _unavailable(phase: ErrorPhase = ErrorPhase.READ) -> CodologyError:
    return CodologyError(ErrorCode.UNAVAILABLE, phase)


def _invalid() -> CodologyError:
    return CodologyError(ErrorCode.INVALID_INPUT, ErrorPhase.PREFLIGHT)


def _text(value: object, label: str, maximum: int) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ValueError(f"{label} must be one bounded, explicit value.")
    return value


def _document(value: object) -> str:
    return dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _digest(value: object) -> str:
    return hashlib.sha256(_document(value).encode("utf-8")).hexdigest()


def _deployments(
    value: LinkedDeclarations | Sequence[LinkedDeclarations],
) -> tuple[LinkedDeclarations, ...]:
    raw = cast(object, value)
    if isinstance(raw, LinkedDeclarations):
        return (raw,)
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        raise TypeError("deployments must hold linked deployments.")
    items = tuple(cast(Sequence[object], raw))
    if not items or any(not isinstance(item, LinkedDeclarations) for item in items):
        raise TypeError("deployments must hold at least one linked deployment.")
    return cast(tuple[LinkedDeclarations, ...], items)


def _scope_digest(closure: ResolvedReadClosure, admitted: AdmittedSetRead) -> str:
    """Digest every fact a continuation binds, including the cursor operation."""
    return _digest(
        [
            [closure.manifest.root.key.identity, closure.manifest.root.key.version],
            [closure.interface.definition.identity, closure.interface.definition.version],
            [admitted.contract.identity, admitted.contract.version],
            [admitted.root.identity, admitted.root.version],
            admitted.closure,
            [member.document() for member in admitted.members],
            admitted.principal,
            admitted.tenant,
            admitted.authority_revision,
            admitted.revision,
            list(admitted.request.projection),
            [admitted.request.order.field, admitted.request.order.direction],
            _canonical_predicate(admitted.request.predicate),
            admitted.request.limit,
            admitted.request.count_requested,
            True,
        ]
    )


def _issue_cursor(scope: str, inner: str) -> str:
    if type(inner) is not str or not inner or len(inner) > _MAX_CURSOR_LENGTH:
        raise _unavailable()
    payload = [_CURSOR_VERSION, scope, inner]
    signature = hmac.new(
        _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
    ).hexdigest()
    token = (
        base64.urlsafe_b64encode(_document([payload, signature]).encode("utf-8"))
        .decode("ascii")
        .rstrip("=")
    )
    if len(token) > _MAX_CURSOR_LENGTH:
        raise _unavailable()
    return token


def _read_cursor(cursor: object) -> tuple[str, str]:
    if type(cursor) is not str or not cursor or len(cursor) > _MAX_CURSOR_LENGTH:
        raise _unavailable()
    try:
        decoded = loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(decoded, list) or len(cast(list[object], decoded)) != 2:
            raise _unavailable()
        payload, signature = cast(list[object], decoded)
        if type(signature) is not str:
            raise _unavailable()
        expected = hmac.new(
            _CURSOR_KEY, _document(payload).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise _unavailable()
        if not isinstance(payload, list) or len(cast(list[object], payload)) != 3:
            raise _unavailable()
        version, scope, inner = cast(list[object], payload)
    except CodologyError:
        raise
    except (binascii.Error, TypeError, ValueError, UnicodeDecodeError):
        raise _unavailable() from None
    if version != _CURSOR_VERSION:
        raise _unavailable()
    if (
        type(scope) is not str
        or len(scope) != 64
        or any(character not in "0123456789abcdef" for character in scope)
    ):
        raise _unavailable()
    if type(inner) is not str or not inner or len(inner) > _MAX_CURSOR_LENGTH:
        raise _unavailable()
    return scope, inner


@dataclass(frozen=True, slots=True)
class SetReadPage:
    """One complete authorized page, its optional count and continuation."""

    rows: tuple[QueryRow[object], ...]
    count: int | None
    next_cursor: str | None
    admission: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "rows", tuple(self.rows))


def _member_keys(admitted: AdmittedSetRead) -> frozenset[DefinitionKey]:
    return frozenset(member.definition for member in admitted.members)


def _complete_page(
    page: object, admitted: AdmittedSetRead, request: SetReadRequest
) -> tuple[tuple[QueryRow[object], ...], int | None, str | None]:
    """Return one complete page or refuse without exposing a partial result."""
    if not isinstance(page, QueryPage):
        raise _unavailable()
    typed_page = cast(QueryPage[object], page)
    rows = cast(object, typed_page.rows)
    if not isinstance(rows, tuple):
        raise _unavailable()
    typed_rows = cast(tuple[object, ...], rows)
    if len(typed_rows) > request.limit:
        raise _unavailable()
    count = cast(object, typed_page.count)
    if count is not None and (type(count) is not int or count < 0):
        raise _unavailable()
    if request.count_requested and count is None:
        raise _unavailable()
    if not request.count_requested and count is not None:
        raise _unavailable()
    next_cursor = cast(object, typed_page.next_cursor)
    if next_cursor is not None:
        if type(next_cursor) is not str or not next_cursor:
            raise _unavailable()
        if len(next_cursor) > _MAX_CURSOR_LENGTH:
            raise _unavailable()
        if len(typed_rows) != request.limit:
            raise _unavailable()
    members = _member_keys(admitted)
    projection = frozenset(request.projection)
    for row in typed_rows:
        if type(row) is not QueryRow:
            raise _unavailable()
        if (
            row.definition not in members
            or type(row.key) is not str
            or not row.key
            or type(row.instance_version) is not int
            or row.instance_version < 0
            or not isinstance(cast(object, row.values), Mapping)
            or frozenset(row.values) != projection
        ):
            raise _unavailable()
    return cast(tuple[QueryRow[object], ...], typed_rows), count, next_cursor


@final
class PinnedSetReadQuery:
    """One host-issued pinned whole-set query surface for a Python consumer."""

    __slots__ = (
        "_host",
        "_reference",
        "_root",
        "_catalog",
        "_deployments",
        "_deployment",
        "_provider",
    )

    def __init__(
        self,
        *,
        host: SetReadHost,
        reference: str,
        expected_root: DefinitionKey,
        catalog: ReadClosureCatalog,
        deployments: LinkedDeclarations | Sequence[LinkedDeclarations],
        deployment: SetReadDeployment,
        provider: SetReadProvider,
    ) -> None:
        if not isinstance(cast(object, host), SetReadHost):
            raise TypeError("host must be a bound SetReadHost.")
        if type(expected_root) is not DefinitionKey:
            raise TypeError("expected_root must be a version-explicit DefinitionKey.")
        if not callable(getattr(catalog, "find", None)):
            raise TypeError("catalog must implement the trusted read-closure lookup.")
        if type(deployment) is not SetReadDeployment:
            raise TypeError("deployment must be a SetReadDeployment.")
        if not callable(getattr(provider, "fetch", None)):
            raise TypeError("provider must implement the whole-set read port.")
        try:
            checked_reference = _text(reference, "reference", _MAX_REFERENCE_LENGTH)
        except ValueError as exc:
            raise TypeError(str(exc)) from None
        self._host = host
        self._reference = checked_reference
        self._root = expected_root
        self._catalog = catalog
        self._deployments = _deployments(deployments)
        self._deployment = deployment
        self._provider = provider

    def __repr__(self) -> str:
        return "PinnedSetReadQuery()"

    def _resolve(self) -> ResolvedReadClosure:
        try:
            return resolve_read_closure(
                self._reference, self._root, self._catalog, self._deployments
            )
        except Exception:
            raise _unavailable(ErrorPhase.PREFLIGHT) from None

    def query(
        self,
        request: SetReadRequest,
        *,
        declared: Mapping[str, object] | None = None,
    ) -> SetReadPage:
        """Authorize and execute one pinned page, or one continuation page."""
        if type(request) is not SetReadRequest:
            raise _invalid()
        scope: str | None = None
        inner: str | None = None
        if request.cursor is not None:
            scope, inner = _read_cursor(request.cursor)
            try:
                internal = replace(request, cursor=inner)
            except (TypeError, ValueError):
                raise _unavailable() from None
        else:
            internal = request

        closure = self._resolve()
        admitted = admit_set_read(
            host=self._host,
            closure=closure,
            deployment=self._deployment,
            request=internal,
            declared=declared,
        )
        if scope is not None:
            expected = _scope_digest(closure, admitted)
            if not hmac.compare_digest(scope, expected):
                raise _unavailable()
        try:
            page = self._provider.fetch(admitted)
        except CodologyError:
            raise
        except Exception:
            raise _unavailable() from None
        rows, count, next_cursor = _complete_page(page, admitted, internal)
        if next_cursor is not None:
            next_cursor = _issue_cursor(_scope_digest(closure, admitted), next_cursor)
        return SetReadPage(rows, count, next_cursor, admitted.revision)


__all__ = ["PinnedSetReadQuery", "SetReadPage"]
