from __future__ import annotations

from pathlib import Path

import pytest

from codology.host.authority.resolver_trust import (
    HostResolverBoundary,
    ResolverTrustRefused,
    ResolverTrustStore,
)

NOW = 10_000.0
NAMESPACE = "workspace-a"
RESOLVER = "resolver-b"
ISSUER = "issuer-a"
RESOLVER_CREDENTIAL = "resolver-credential-that-is-independent-0001"
ISSUER_CREDENTIAL = "issuer-credential-that-is-independent-0002"


class FakeClock:
    def __init__(self, value: float = NOW) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


def enroll(
    path: Path,
    *,
    issuer_audience: str = RESOLVER,
    resolver_credential: str = RESOLVER_CREDENTIAL,
    issuer_credential: str = ISSUER_CREDENTIAL,
    issuer_expiry: float = NOW + 100,
    resolver_expiry: float = NOW + 100,
    issuer_namespace: str = NAMESPACE,
) -> tuple[ResolverTrustStore, FakeClock, HostResolverBoundary]:
    trust = ResolverTrustStore(path)
    trust.initialize()
    trust.enroll(
        host_id=ISSUER,
        role="issuer",
        namespace=issuer_namespace,
        audience=issuer_audience,
        credential=issuer_credential,
        expires_at=issuer_expiry,
    )
    trust.enroll(
        host_id=RESOLVER,
        role="resolver",
        namespace=NAMESPACE,
        audience=RESOLVER,
        credential=resolver_credential,
        expires_at=resolver_expiry,
    )
    clock = FakeClock()
    boundary = HostResolverBoundary(
        trust,
        host_id=RESOLVER,
        namespace=NAMESPACE,
        credential=resolver_credential,
        clock=clock,
    )
    return trust, clock, boundary


def test_authorized_issuer_delivers_locator_after_stable_enrollment_reopen(tmp_path: Path) -> None:
    trust, _, _boundary = enroll(tmp_path / "trust.sqlite3")
    reopened = ResolverTrustStore(tmp_path / "trust.sqlite3")
    reopened_boundary = HostResolverBoundary(
        reopened,
        host_id=RESOLVER,
        namespace=NAMESPACE,
        credential=RESOLVER_CREDENTIAL,
        clock=lambda: NOW,
    )
    seen: list[str] = []

    result = reopened_boundary.receive(
        "opaque-locator",
        issuer_credential=ISSUER_CREDENTIAL,
        resolve=lambda locator: seen.append(locator) or "resolved",
    )

    assert result == "resolved"
    assert seen == ["opaque-locator"]
    assert trust is not reopened


def test_wrong_credential_is_refused_before_resolver_callback(tmp_path: Path) -> None:
    _, _, boundary = enroll(tmp_path / "trust.sqlite3")
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential="caller-asserted-host-credential-000000",
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_resolver_enrollment_cannot_authenticate_as_issuer(tmp_path: Path) -> None:
    _, _, boundary = enroll(tmp_path / "trust.sqlite3")
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=RESOLVER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


@pytest.mark.parametrize("revoked_host", [ISSUER, RESOLVER])
def test_revoked_enrollment_is_refused_before_resolver_callback(
    tmp_path: Path, revoked_host: str
) -> None:
    trust, _, boundary = enroll(tmp_path / "trust.sqlite3")
    trust.revoke(revoked_host)
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


@pytest.mark.parametrize("expired_host", [ISSUER, RESOLVER])
def test_expired_enrollment_is_refused_before_resolver_callback(
    tmp_path: Path, expired_host: str
) -> None:
    expiry = NOW if expired_host == ISSUER else NOW + 100
    resolver_expiry = NOW if expired_host == RESOLVER else NOW + 100
    _, _, boundary = enroll(
        tmp_path / "trust.sqlite3",
        issuer_expiry=expiry,
        resolver_expiry=resolver_expiry,
    )
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_wrong_issuer_audience_is_refused_before_resolver_callback(tmp_path: Path) -> None:
    _, _, boundary = enroll(tmp_path / "trust.sqlite3", issuer_audience="other-resolver")
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_wrong_namespace_is_refused_before_resolver_callback(tmp_path: Path) -> None:
    _, _, boundary = enroll(tmp_path / "trust.sqlite3", issuer_namespace="other-namespace")
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_resolver_credential_must_match_configured_local_enrollment(tmp_path: Path) -> None:
    trust, clock, _ = enroll(tmp_path / "trust.sqlite3")
    boundary = HostResolverBoundary(
        trust,
        host_id=RESOLVER,
        namespace=NAMESPACE,
        credential="wrong-resolver-credential-is-not-the-enrollment-0000",
        clock=clock,
    )
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_wrong_stable_resolver_identity_is_refused_before_callback(tmp_path: Path) -> None:
    trust, clock, _ = enroll(tmp_path / "trust.sqlite3")
    boundary = HostResolverBoundary(
        trust,
        host_id="caller-selected-resolver",
        namespace=NAMESPACE,
        credential=RESOLVER_CREDENTIAL,
        clock=clock,
    )
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []


def test_unavailable_trust_store_refuses_before_resolver_callback(tmp_path: Path) -> None:
    trust = ResolverTrustStore(tmp_path / "missing" / "trust.sqlite3")
    boundary = HostResolverBoundary(
        trust,
        host_id=RESOLVER,
        namespace=NAMESPACE,
        credential=RESOLVER_CREDENTIAL,
        clock=lambda: NOW,
    )
    calls: list[str] = []

    with pytest.raises(ResolverTrustRefused):
        boundary.receive(
            "opaque-locator",
            issuer_credential=ISSUER_CREDENTIAL,
            resolve=lambda locator: calls.append(locator),
        )

    assert calls == []
