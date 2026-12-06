"""Focused behavior for the workspace-local immutable artifact channel.

The cases publish real archive bytes into a workspace-only index, then check
exact-version pull, external trust, immutability, refusal paths and retention.
No artifact reaches a public index and no credential enters a receipt.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
import zipfile
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from codology.artifacts.build import (
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    digest_bytes,
    digest_path,
    write_provenance,
)
from codology.artifacts.channel import (
    ArtifactRef,
    ArtifactUnavailable,
    ChannelBoundary,
    ChannelPolicy,
    ImmutableVersion,
    LatestRefused,
    PublishDenied,
    TrustedArtifact,
    TrustPolicy,
    TrustViolation,
    list_versions,
    prune,
    publish,
    pull,
    retain,
    retire,
)

_REPO = Path(__file__).resolve().parents[1]
_WORK = _REPO / ".tmp" / f"artifact-channel-{uuid.uuid4().hex[:8]}"
_SECRET = "channel-test-secret-never-in-evidence"


@pytest.fixture(scope="module")
def work() -> Iterator[Path]:
    _WORK.mkdir(parents=True, exist_ok=True)
    yield _WORK
    shutil.rmtree(_WORK, ignore_errors=True)


def _closure(tag: str) -> tuple[PinnedComponent, ...]:
    digest = digest_bytes(f"dependency-{tag}".encode())
    return (
        PinnedComponent("child", "1.0.0", "dependency", digest),
        PinnedComponent("grandchild", "2.0.0", "transitive", digest_bytes(b"transitive")),
    )


def _wheel(path: Path, version: str, tag: str) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "fixture_dist-1.0.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: fixture-dist\nVersion: {version}\n",
        )
        archive.writestr("fixture_dist/__init__.py", f"__version__ = {version!r}\n")
        archive.writestr("fixture_dist/handler.py", f"TAG = {tag!r}\n")
    return path


def _candidate(
    directory: Path, name: str, version: str, revision: str, tag: str
) -> tuple[Path, Path, TrustedArtifact, ArtifactProvenance]:
    artifact = _wheel(directory / f"{name}-{version}-{tag}.whl", version, tag)
    ref = ArtifactRef(WHEEL, name, version)
    closure = _closure(tag)
    provenance = ArtifactProvenance(
        format=PROVENANCE_FORMAT,
        kind=WHEEL,
        name=name,
        version=version,
        digest=digest_path(artifact),
        revision=revision,
        files=archive_files(artifact, WHEEL),
        closure=closure,
    )
    record = write_provenance(directory / f"{artifact.name}.provenance.json", provenance)
    trusted = TrustedArtifact(ref, revision, digest_path(artifact), closure)
    return artifact, record, trusted, provenance


def _policy(work: Path, label: str) -> ChannelPolicy:
    return ChannelPolicy(work, f"channels/{label}", {"publisher": _SECRET})


def _publish(
    policy: ChannelPolicy,
    trusted: TrustedArtifact,
    artifact: Path,
    record: Path,
) -> None:
    publish(
        policy,
        TrustPolicy((trusted,)),
        trusted.ref,
        artifact,
        record,
        principal="publisher",
        credential=_SECRET,
    )


def test_publish_two_exact_versions_and_pull_each_with_full_closure(work: Path) -> None:
    label = "exact-versions"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    first = _candidate(directory, "fixture-a", "1.0.0", "rev-a", "first")
    second = _candidate(directory, "fixture-a", "2.0.0", "rev-b", "second")
    for candidate in (first, second):
        _publish(policy, candidate[2], candidate[0], candidate[1])

    assert list_versions(policy, name="fixture-a") == ("1.0.0", "2.0.0")
    for candidate in (first, second):
        trusted = candidate[2]
        pulled = pull(
            policy,
            TrustPolicy((trusted,)),
            trusted.ref,
            destination=work / label / "pulled",
        )
        assert pulled.digest == trusted.digest
        assert digest_path(pulled.path) == trusted.digest
        assert pulled.revision == trusted.revision
        assert pulled.closure == trusted.closure
        assert pulled.provenance.digest == trusted.digest
        assert (pulled.path.parent / f"{pulled.path.name}.provenance.json").is_file()


def test_moving_version_reference_is_refused(work: Path) -> None:
    label = "no-latest"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    candidate = _candidate(directory, "fixture-b", "1.0.0", "rev-a", "only")
    _publish(policy, candidate[2], candidate[0], candidate[1])

    with pytest.raises(LatestRefused):
        ArtifactRef(WHEEL, "fixture-b", "latest")
    moving = ArtifactRef.__new__(ArtifactRef)
    object.__setattr__(moving, "kind", WHEEL)
    object.__setattr__(moving, "name", "fixture-b")
    object.__setattr__(moving, "version", "latest")
    with pytest.raises(LatestRefused):
        pull(policy, TrustPolicy((candidate[2],)), moving)


def test_same_version_with_different_bytes_cannot_overwrite(work: Path) -> None:
    label = "immutable"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    first = _candidate(directory, "fixture-c", "1.0.0", "rev-a", "first")
    second = _candidate(directory, "fixture-c", "1.0.0", "rev-a", "different")
    _publish(policy, first[2], first[0], first[1])

    with pytest.raises(ImmutableVersion):
        _publish(policy, second[2], second[0], second[1])

    pulled = pull(policy, TrustPolicy((first[2],)), first[2].ref)
    assert pulled.digest == first[2].digest
    assert digest_path(pulled.path) == first[2].digest
    with pytest.raises(TrustViolation):
        pull(policy, TrustPolicy((second[2],)), second[2].ref)


def test_unauthorized_publisher_and_wrong_credential_are_denied(work: Path) -> None:
    label = "authorization"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    candidate = _candidate(directory, "fixture-d", "1.0.0", "rev-a", "only")

    with pytest.raises(PublishDenied):
        publish(
            policy,
            TrustPolicy((candidate[2],)),
            candidate[2].ref,
            candidate[0],
            candidate[1],
            principal="stranger",
            credential=_SECRET,
        )
    with pytest.raises(PublishDenied):
        publish(
            policy,
            TrustPolicy((candidate[2],)),
            candidate[2].ref,
            candidate[0],
            candidate[1],
            principal="publisher",
            credential="wrong-credential",
        )
    with pytest.raises(ArtifactUnavailable):
        pull(policy, TrustPolicy((candidate[2],)), candidate[2].ref)


def test_tampered_artifact_and_stored_blob_are_refused(work: Path) -> None:
    label = "tampered"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    artifact, record, trusted, _ = _candidate(directory, "fixture-e", "1.0.0", "rev-a", "clean")
    tampered = directory / "tampered.whl"
    tampered.write_bytes(artifact.read_bytes() + b"tamper")
    with pytest.raises(TrustViolation):
        _publish(policy, trusted, tampered, record)

    _publish(policy, trusted, artifact, record)
    blobs = list((work / policy.channel / "blobs").rglob("*.whl"))
    assert len(blobs) == 1
    with blobs[0].open("ab") as stream:
        stream.write(b"tamper")
    with pytest.raises(TrustViolation):
        pull(policy, TrustPolicy((trusted,)), trusted.ref)


def test_tampered_stored_provenance_is_refused(work: Path) -> None:
    label = "provenance-tamper"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    artifact, record, trusted, _ = _candidate(directory, "fixture-f", "1.0.0", "rev-a", "original")
    _publish(policy, trusted, artifact, record)

    index = work / policy.channel / "channel.sqlite3"
    with sqlite3.connect(index) as connection:
        document = json.loads(
            connection.execute(
                "SELECT provenance FROM artifact WHERE name = ?", ("fixture-f",)
            ).fetchone()[0]
        )
        document["closure"] = []
        connection.execute(
            "UPDATE artifact SET provenance = ? WHERE name = ?",
            (json.dumps(document), "fixture-f"),
        )
    with pytest.raises(TrustViolation):
        pull(policy, TrustPolicy((trusted,)), trusted.ref)
    assert trusted.digest == digest_path(artifact)


def test_channel_cannot_leave_the_authorized_workspace(work: Path) -> None:
    label = "boundary"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    candidate = _candidate(directory, "fixture-g", "1.0.0", "rev-a", "clean")
    escape = f"../{label}-outside"
    escaped_policy = ChannelPolicy(work, escape, {"publisher": _SECRET})
    with pytest.raises(ChannelBoundary):
        _publish(escaped_policy, candidate[2], candidate[0], candidate[1])
    assert not (work.parent / f"{label}-outside").exists()

    absolute = ChannelPolicy(work, str(work / "channels" / label), {"publisher": _SECRET})
    with pytest.raises(ChannelBoundary):
        _publish(absolute, candidate[2], candidate[0], candidate[1])


def test_receipt_is_redacted(work: Path) -> None:
    label = "receipt"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    candidate = _candidate(directory, "fixture-h", "1.0.0", "rev-a", "clean")
    receipt = publish(
        policy,
        TrustPolicy((candidate[2],)),
        candidate[2].ref,
        candidate[0],
        candidate[1],
        principal="publisher",
        credential=_SECRET,
    )
    rendered = json.dumps(receipt.to_dict())
    assert _SECRET not in rendered
    assert set(receipt.to_dict()) == {
        "format",
        "action",
        "state",
        "actor",
        "channel",
        "artifact",
        "revision",
        "digest",
        "closure_digest",
        "at",
    }
    assert receipt.actor == "publisher"
    assert receipt.digest == candidate[2].digest


def test_retirement_and_retention_never_lose_pinned_artifacts(work: Path) -> None:
    label = "retention"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    candidates = [
        _candidate(directory, "fixture-i", version, "rev-a", f"tag-{index}")
        for index, version in enumerate(("1.0.0", "2.0.0", "3.0.0"))
    ]
    for candidate in candidates:
        _publish(policy, candidate[2], candidate[0], candidate[1])
    pinned = [candidates[0][2].ref, candidates[1][2].ref]
    retain(
        policy,
        candidates[0][2].ref,
        principal="publisher",
        credential=_SECRET,
    )
    for candidate in candidates:
        retire(
            policy,
            candidate[2].ref,
            principal="publisher",
            credential=_SECRET,
        )
    assert list_versions(policy, name="fixture-i") == ()

    removed = prune(policy, principal="publisher", credential=_SECRET, pinned=pinned)
    assert [item.ref for item in removed] == [candidates[2][2].ref]
    for candidate in candidates[:2]:
        pulled = pull(policy, TrustPolicy((candidate[2],)), candidate[2].ref)
        assert pulled.digest == candidate[2].digest
    with pytest.raises(ArtifactUnavailable):
        pull(policy, TrustPolicy((candidates[2][2],)), candidates[2][2].ref)


def test_concurrent_publication_of_one_version_is_serialized(work: Path) -> None:
    label = "concurrency"
    directory = work / label / "source"
    directory.mkdir(parents=True)
    policy = _policy(work, label)
    first = _candidate(directory, "fixture-j", "1.0.0", "rev-a", "thread-a")
    second = _candidate(directory, "fixture-j", "1.0.0", "rev-a", "thread-b")
    barrier = Barrier(2)

    def submit(candidate: tuple[Path, Path, TrustedArtifact, ArtifactProvenance]) -> str:
        barrier.wait(timeout=10)
        try:
            _publish(policy, candidate[2], candidate[0], candidate[1])
        except ImmutableVersion:
            return "immutable"
        return "published"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(submit, (first, second)))

    assert sorted(outcomes) == ["immutable", "published"]
    winner = first if outcomes[0] == "published" else second
    pulled = pull(policy, TrustPolicy((winner[2],)), winner[2].ref)
    assert pulled.digest == winner[2].digest
