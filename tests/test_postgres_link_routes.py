"""Focused, backend-free checks for the product PostgreSQL read/route boundary."""

from __future__ import annotations

# pyright: reportArgumentType=false, reportPrivateUsage=false
from collections.abc import Sequence
from typing import cast

import pytest

from codology.adapters.postgres.adapter import BoundPostgres, PostgresReadProvider
from codology.adapters.postgres.binding import (
    CapabilityUnavailable,
    PostgresBindingRequest,
    PostgresCapability,
    PostgresHost,
    PostgresLink,
    PostgresProof,
    PostgresResource,
)
from codology.adapters.postgres.link_routes import PostgresLinkRoutes
from codology.adapters.value_codec import CODEC_REVISION, FieldCodec, StorageProfile, ValueCodec
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.link_graph import BoundLink, BoundLinkGraph, BoundResource
from codology.read.link_plan import LinkRoutePlan
from codology.read.link_traversal import LinkTraversalRejected

_SOURCE = DefinitionKey("guide.member", "1.0.0")
_TARGET = DefinitionKey("guide.book", "1.0.0")
_CAPABILITIES = frozenset(
    {PostgresCapability.READ_REF, PostgresCapability.LINK, PostgresCapability.FUNCTION}
)


def _codec(definition: DefinitionKey, table: str) -> ValueCodec:
    field = FieldCodec("label", LogicalType.TEXT, lambda value: True, True, False)
    return ValueCodec(
        definition,
        CODEC_REVISION,
        StorageProfile.POSTGRESQL,
        table,
        {"label": field},
        {"label": "label"},
    )


def _link(*, unique: bool = False, cardinality: str = "one") -> PostgresLink:
    return PostgresLink(
        "book",
        _TARGET,
        cardinality,
        True,
        "source",
        ("tenant", "book_id"),
        ("tenant", "id"),
        unique,
    )


def _resources(link: PostgresLink) -> tuple[PostgresResource, ...]:
    return (
        PostgresResource(
            _codec(_SOURCE, "member_record"), "id", "tenant", "scope", "version", (link,)
        ),
        PostgresResource(_codec(_TARGET, "book_record"), "id", "tenant", "scope", "version"),
    )


def _graph(edge: BoundLink) -> BoundLinkGraph:
    resources = {
        _SOURCE: BoundResource(_SOURCE, "owner", True, "member_record", "id", "tenant", "scope"),
        _TARGET: BoundResource(_TARGET, "owner", True, "book_record", "id", "tenant", "scope"),
    }
    return BoundLinkGraph(resources=resources, edges=(edge,))


def _bound_edge(*, unique: bool = False, cardinality: str = "one") -> BoundLink:
    return BoundLink(
        _SOURCE,
        "book",
        _TARGET,
        cardinality,
        "optional",
        "navigable",
        "book_id",
        unique,
        "source",
    )


class _Cursor:
    def fetchall(self) -> Sequence[Sequence[object]]:
        return []

    def fetchone(self) -> tuple[object, ...] | None:
        return ("reader", "off", "16.9", 1)


class _Connection:
    def execute(self, statement: str, params: Sequence[object] = ()) -> _Cursor:
        return _Cursor()

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


class _Session:
    def __init__(self) -> None:
        self.connection = _Connection()
        self.role = "reader"
        self.closed = False

    def close(self) -> None:
        self.closed = True


class _Bound:
    def __init__(
        self,
        resources: tuple[PostgresResource, ...],
        *,
        capabilities: frozenset[PostgresCapability] = _CAPABILITIES,
        drift: bool = False,
    ) -> None:
        self.request = PostgresBindingRequest(
            PostgresHost("case_schema", "host-owned", "map-v1", "writer", "reader"),
            resources,
            capabilities,
        )
        self.proof = PostgresProof(
            "case_schema",
            "map-v1",
            "16.9",
            "writer",
            "reader",
            capabilities,
            {f"{_SOURCE.identity}@{_SOURCE.version}": "source-digest"},
            "catalog-digest",
        )
        self._resources = resources
        self._drift = drift

    def require(self, capability: PostgresCapability) -> None:
        if capability not in self.proof.capabilities:
            raise CapabilityUnavailable("capability not selected")

    def resource(self, definition: DefinitionKey) -> PostgresResource:
        for item in self._resources:
            if item.definition == definition:
                return item
        raise AssertionError("no resource")

    def declaration(self, source: DefinitionKey, name: str) -> PostgresLink:
        for link in self.resource(source).links:
            if link.name == name:
                return link
        raise AssertionError("no declaration")

    def recheck_read(self, session: _Session) -> Exception | None:
        return None

    def open_session(self, *, writable: bool = True) -> _Session:
        return _Session()


def _request_for(
    link: PostgresLink, *, capabilities: frozenset[PostgresCapability] = _CAPABILITIES
) -> PostgresBindingRequest:
    return PostgresBindingRequest(
        PostgresHost("case_schema", "host-owned", "map-v1", "writer", "reader"),
        _resources(link),
        capabilities,
    )


def test_route_executor_refuses_unselected_link_capability() -> None:
    request = _request_for(_link(), capabilities=_CAPABILITIES - {PostgresCapability.LINK})
    proof = PostgresProof(
        "case_schema",
        "map-v1",
        "16.9",
        "writer",
        "reader",
        request.capabilities,
        {},
        "catalog-digest",
    )
    bound = BoundPostgres(request, proof, lambda dsn: _Connection())
    with pytest.raises(CapabilityUnavailable):
        PostgresLinkRoutes(cast(object, bound), _graph(_bound_edge()))


def test_route_executor_refuses_declaration_that_disagrees_with_graph() -> None:
    bound = _Bound(_resources(_link(cardinality="one")))
    with pytest.raises(LinkTraversalRejected):
        PostgresLinkRoutes(cast(object, bound), _graph(_bound_edge(cardinality="many")))


def test_route_executor_refuses_unproven_unique_target() -> None:
    bound = _Bound(_resources(_link(unique=False)))
    with pytest.raises(LinkTraversalRejected):
        PostgresLinkRoutes(cast(object, bound), _graph(_bound_edge(unique=True)))


def _current_catalog(*args: object, **kwargs: object) -> None:
    return None


def _drifted_catalog(*args: object, **kwargs: object) -> Exception:
    return RuntimeError("catalog drift")


def test_route_executor_accepts_proven_unique_target_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("codology.adapters.postgres.link_routes.recheck", _current_catalog)
    bound = _Bound(_resources(_link(unique=True)))
    routes = PostgresLinkRoutes(cast(object, bound), _graph(_bound_edge(unique=True)))
    plan = LinkRoutePlan(_SOURCE, (_bound_edge(unique=True),), 1)
    assert routes.supports_route(plan) is True


def test_route_executor_refuses_stale_catalog_before_a_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("codology.adapters.postgres.link_routes.recheck", _drifted_catalog)
    bound = _Bound(_resources(_link()))
    routes = PostgresLinkRoutes(cast(object, bound), _graph(_bound_edge()))
    plan = LinkRoutePlan(_SOURCE, (_bound_edge(),), 1)
    assert routes.supports_route(plan) is False


def test_read_provider_exposes_pinned_codec_and_binding_fingerprint() -> None:
    bound = _Bound(_resources(_link()))
    session = _Session()
    provider = PostgresReadProvider(cast(object, bound), cast(object, session))
    assert provider.codec_for(_SOURCE) is bound.resource(_SOURCE).codec
    first = provider.query_binding_fingerprint(_SOURCE)
    assert isinstance(first, str) and first
    assert provider.query_binding_fingerprint(_TARGET) is None
    assert provider.query_binding_fingerprint(_SOURCE) == first
