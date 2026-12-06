"""Workspace-local immutable channel for published artifacts.

The channel stores content-addressed bytes and an index in a directory that
must stay under an explicitly named workspace root. Every admission and pull
uses an exact version plus a trust policy whose digests and dependency
closures are supplied from outside the artifact payload. No network index,
publication endpoint, signature or identity is created here.
"""

from __future__ import annotations

import hmac
import json
import re
import sqlite3
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

from codology.artifacts.build import (
    ONTOLOGY,
    SDIST,
    WHEEL,
    ArtifactBuildError,
    ArtifactProvenance,
    PinnedComponent,
    digest_bytes,
    digest_path,
    read_provenance,
    verify_artifact,
)

CHANNEL_FORMAT: Final = "codology.artifact-channel/1"
RECEIPT_FORMAT: Final = "codology.channel-receipt/1"
_INDEX_NAME: Final = "channel.sqlite3"
_KINDS: Final = frozenset({WHEEL, SDIST, ONTOLOGY})
_DIGEST_PATTERN: Final = re.compile(r"sha256:[0-9a-f]{64}")
_VERSION_PATTERN: Final = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]*")
_NON_VERSIONS: Final = frozenset({"latest", "newest", "head", "current", "*", "any"})

_DDL: Final = (
    """CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS artifact (
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        revision TEXT NOT NULL,
        digest TEXT NOT NULL,
        closure_digest TEXT NOT NULL,
        provenance TEXT NOT NULL,
        blob TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('active', 'retired')),
        published_at TEXT NOT NULL,
        PRIMARY KEY (kind, name, version)
    )""",
    """CREATE TABLE IF NOT EXISTS retention (
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        retained_at TEXT NOT NULL,
        PRIMARY KEY (kind, name, version)
    )""",
    """CREATE TABLE IF NOT EXISTS channel_event (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        kind TEXT NOT NULL,
        name TEXT NOT NULL,
        version TEXT NOT NULL,
        detail TEXT NOT NULL
    )""",
)


class ChannelError(ValueError):
    """A channel operation cannot be admitted."""


class ChannelBoundary(ChannelError):
    """A channel path leaves the explicitly authorized workspace."""


class PublishDenied(ChannelError):
    """The caller has no authority to change channel state."""


class ImmutableVersion(ChannelError):
    """An exact version already carries different bytes or is retired."""


class TrustViolation(ChannelError):
    """Artifact, provenance or closure disagrees with the external trust source."""


class ArtifactUnavailable(ChannelError):
    """No admitted artifact exists for the exact reference."""


class LatestRefused(ChannelError):
    """A moving version reference was supplied instead of an exact version."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _version(value: str) -> str:
    if value.casefold() in _NON_VERSIONS:
        raise LatestRefused("a moving version reference is not an artifact identity")
    if not _VERSION_PATTERN.fullmatch(value):
        raise ChannelError("version is not an exact version")
    return value


def _check_ref(ref: ArtifactRef) -> None:
    if (
        ref.kind not in _KINDS
        or not ref.name
        or ref.name in (".", "..")
        or "/" in ref.name
        or "\\" in ref.name
    ):
        raise ChannelError("artifact reference is invalid")
    _version(ref.version)


@dataclass(frozen=True, slots=True)
class ArtifactRef:
    """An exact, non-moving artifact identity."""

    kind: str
    name: str
    version: str

    def __post_init__(self) -> None:
        if self.kind not in _KINDS:
            raise ChannelError("unsupported artifact kind")
        if not self.name or self.name in (".", "..") or "/" in self.name or "\\" in self.name:
            raise ChannelError("artifact name is not a plain file name")
        _version(self.version)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.kind, self.name, self.version)

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "name": self.name, "version": self.version}


def closure_digest(closure: Sequence[PinnedComponent]) -> str:
    """Identify a complete dependency closure independently of its payload."""
    rendered = [
        {"name": item.name, "version": item.version, "kind": item.kind, "digest": item.digest}
        for item in closure
    ]
    return digest_bytes(json.dumps(rendered, sort_keys=True, separators=(",", ":")).encode("utf-8"))


@dataclass(frozen=True, slots=True)
class TrustedArtifact:
    """One artifact admitted by a source outside the published payload."""

    ref: ArtifactRef
    revision: str
    digest: str
    closure: tuple[PinnedComponent, ...]

    def __post_init__(self) -> None:
        if not _DIGEST_PATTERN.fullmatch(self.digest):
            raise TrustViolation("trusted digest is not a SHA-256 value")
        if not self.revision:
            raise TrustViolation("trusted artifact has no pinned revision")
        seen: set[tuple[str, str, str]] = set()
        for item in self.closure:
            identity = (item.name, item.version, item.kind)
            if identity in seen or not _DIGEST_PATTERN.fullmatch(item.digest):
                raise TrustViolation("trusted closure is invalid")
            seen.add(identity)

    @property
    def closure_digest(self) -> str:
        return closure_digest(self.closure)

    def to_dict(self) -> dict[str, object]:
        return {
            "artifact": self.ref.to_dict(),
            "revision": self.revision,
            "digest": self.digest,
            "closure": [
                {
                    "name": item.name,
                    "version": item.version,
                    "kind": item.kind,
                    "digest": item.digest,
                }
                for item in self.closure
            ],
        }


@dataclass(frozen=True, slots=True)
class TrustPolicy:
    """Exact trust anchors; it never reads a digest from the channel."""

    entries: tuple[TrustedArtifact, ...]

    def find(self, ref: ArtifactRef) -> TrustedArtifact:
        matches = [entry for entry in self.entries if entry.ref == ref]
        if not matches:
            raise TrustViolation("no trusted record for that exact artifact")
        if len(matches) != 1:
            raise TrustViolation("trust policy has ambiguous entries for that artifact")
        return matches[0]

    def to_dict(self) -> dict[str, object]:
        return {"entries": [entry.to_dict() for entry in self.entries]}


@dataclass(frozen=True, slots=True)
class ChannelPolicy:
    """A workspace-scoped channel and its named publishers.

    ``publishers`` maps a principal name to a credential held by the caller.
    It is never serialised into a receipt, index or evidence record.
    """

    workspace: Path
    channel: str
    publishers: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "publishers", MappingProxyType(dict(self.publishers)))


@dataclass(frozen=True, slots=True)
class ChannelReceipt:
    """A redacted record of one channel state change."""

    action: str
    state: str
    actor: str
    channel: str
    ref: ArtifactRef
    revision: str
    digest: str
    closure_digest: str
    at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "format": RECEIPT_FORMAT,
            "action": self.action,
            "state": self.state,
            "actor": self.actor,
            "channel": self.channel,
            "artifact": self.ref.to_dict(),
            "revision": self.revision,
            "digest": self.digest,
            "closure_digest": self.closure_digest,
            "at": self.at,
        }


@dataclass(frozen=True, slots=True)
class PulledArtifact:
    """A verified artifact obtained at one exact version and digest."""

    ref: ArtifactRef
    revision: str
    path: Path
    provenance: ArtifactProvenance
    digest: str
    closure: tuple[PinnedComponent, ...]


def _channel_dir(policy: ChannelPolicy) -> Path:
    workspace = policy.workspace.resolve()
    name = policy.channel
    if not name or Path(name).is_absolute():
        raise ChannelBoundary("channel must be a workspace-relative directory")
    parts = Path(name).parts
    if not parts or any(part in (".", "..") for part in parts):
        raise ChannelBoundary("channel must be a dedicated workspace subdirectory")
    target = (workspace / name).resolve()
    if target == workspace or not target.is_relative_to(workspace):
        raise ChannelBoundary("channel leaves the authorized workspace")
    return target


def _authorize(policy: ChannelPolicy, principal: str, credential: str) -> None:
    expected = policy.publishers.get(principal)
    if not principal or expected is None or not hmac.compare_digest(expected, credential):
        raise PublishDenied("caller is not authorized for channel changes")


def _read_provenance(path: Path) -> ArtifactProvenance:
    try:
        return read_provenance(path)
    except (ArtifactBuildError, OSError, ValueError) as exc:
        raise TrustViolation("provenance record cannot be admitted") from exc


def _parse_provenance(document: str) -> ArtifactProvenance:
    try:
        return ArtifactProvenance.from_dict(json.loads(document))
    except (ArtifactBuildError, OSError, ValueError) as exc:
        raise TrustViolation("stored provenance record is invalid") from exc


def _admit(path: Path, provenance: ArtifactProvenance, trusted: TrustedArtifact) -> None:
    if (
        provenance.kind != trusted.ref.kind
        or provenance.name != trusted.ref.name
        or provenance.version != trusted.ref.version
        or provenance.revision != trusted.revision
        or provenance.digest != trusted.digest
        or provenance.closure != trusted.closure
    ):
        raise TrustViolation("provenance disagrees with the external trust source")
    try:
        verify_artifact(path, provenance, trusted_digest=trusted.digest)
    except ArtifactBuildError as exc:
        raise TrustViolation("artifact bytes cannot be admitted") from exc


@contextmanager
def _connection(channel: Path, *, create: bool) -> Generator[sqlite3.Connection]:
    database = (channel / _INDEX_NAME).resolve()
    if not database.parent.is_relative_to(channel.resolve()):
        raise ChannelBoundary("channel index leaves the channel directory")
    if create:
        channel.mkdir(parents=True, exist_ok=True)
    elif not database.is_file():
        raise ArtifactUnavailable("channel index is absent")
    connection = sqlite3.connect(database, timeout=30.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    try:
        yield connection
    finally:
        connection.close()


def _initialise(connection: sqlite3.Connection) -> None:
    for statement in _DDL:
        connection.execute(statement)
    row = connection.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()
    if row is None:
        connection.execute("INSERT INTO meta (key, value) VALUES ('format', ?)", (CHANNEL_FORMAT,))
    elif row["value"] != CHANNEL_FORMAT:
        raise ChannelBoundary("channel index has an unsupported format")


@contextmanager
def _write_transaction(connection: sqlite3.Connection) -> Generator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")


def _blob_path(channel: Path, trusted: TrustedArtifact, filename: str) -> Path:
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise ChannelBoundary("artifact file name is not a plain file name")
    prefix = trusted.digest.removeprefix("sha256:")
    return channel / "blobs" / prefix / filename


def _store_blob(
    channel: Path, artifact: Path, trusted: TrustedArtifact
) -> tuple[Path, bool, bytes]:
    data = artifact.read_bytes()
    if digest_bytes(data) != trusted.digest:
        raise TrustViolation("artifact bytes changed before publication")
    blob = _blob_path(channel, trusted, artifact.name)
    blob.parent.mkdir(parents=True, exist_ok=True)
    try:
        with blob.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        if digest_path(blob) != trusted.digest:
            raise TrustViolation("content-addressed blob path collided") from None
        return blob, False, data
    return blob, True, data


def _drop_orphan(connection: sqlite3.Connection, channel: Path, blob: Path) -> None:
    relative = str(blob.relative_to(channel)) if blob.is_relative_to(channel) else str(blob)
    referenced = connection.execute("SELECT 1 FROM artifact WHERE blob = ? LIMIT 1", (relative,))
    if referenced.fetchone() is None:
        blob.unlink(missing_ok=True)


def _record_event(
    connection: sqlite3.Connection,
    *,
    actor: str,
    action: str,
    ref: ArtifactRef,
    detail: str,
) -> None:
    connection.execute(
        "INSERT INTO channel_event (occurred_at, actor, action, kind, name, version, detail) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_now(), actor, action, ref.kind, ref.name, ref.version, detail),
    )


def _receipt(
    *,
    policy: ChannelPolicy,
    action: str,
    state: str,
    actor: str,
    ref: ArtifactRef,
    revision: str,
    digest: str,
    closure: str,
) -> ChannelReceipt:
    return ChannelReceipt(
        action=action,
        state=state,
        actor=actor,
        channel=policy.channel,
        ref=ref,
        revision=revision,
        digest=digest,
        closure_digest=closure,
        at=_now(),
    )


def publish(
    policy: ChannelPolicy,
    trust: TrustPolicy,
    ref: ArtifactRef,
    artifact: Path,
    provenance_path: Path,
    *,
    principal: str,
    credential: str,
) -> ChannelReceipt:
    """Admit one exact artifact into the immutable channel.

    A second publication of the same identity is idempotent only with the same
    trusted bytes and closure; differing bytes or a retired identity are
    refused. The credential is checked but never recorded.
    """
    channel = _channel_dir(policy)
    _check_ref(ref)
    _authorize(policy, principal, credential)
    trusted = trust.find(ref)
    provenance = _read_provenance(provenance_path)
    _admit(artifact, provenance, trusted)

    with _connection(channel, create=True) as connection:
        _initialise(connection)
        blob = _blob_path(channel, trusted, artifact.name)
        created = False
        try:
            with _write_transaction(connection):
                row = connection.execute(
                    "SELECT digest, closure_digest, revision, state, blob FROM artifact "
                    "WHERE kind = ? AND name = ? AND version = ?",
                    ref.key,
                ).fetchone()
                if row is not None:
                    if (
                        row["state"] != "active"
                        or row["digest"] != trusted.digest
                        or row["closure_digest"] != trusted.closure_digest
                        or row["revision"] != trusted.revision
                    ):
                        raise ImmutableVersion("exact version already carries other bytes")
                    state = "already_published"
                    blob = channel / str(row["blob"])
                else:
                    blob, created, _ = _store_blob(channel, artifact, trusted)
                    connection.execute(
                        "INSERT INTO artifact (kind, name, version, revision, digest, "
                        "closure_digest, provenance, blob, state, published_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
                        (
                            ref.kind,
                            ref.name,
                            ref.version,
                            trusted.revision,
                            trusted.digest,
                            trusted.closure_digest,
                            json.dumps(provenance.to_dict(), sort_keys=True, separators=(",", ":")),
                            str(blob.relative_to(channel)),
                            _now(),
                        ),
                    )
                    state = "published"
                _record_event(
                    connection,
                    actor=principal,
                    action="publish",
                    ref=ref,
                    detail=state,
                )
        except BaseException:
            if created:
                _drop_orphan(connection, channel, blob)
            raise

    return _receipt(
        policy=policy,
        action="publish",
        state=state,
        actor=principal,
        ref=ref,
        revision=trusted.revision,
        digest=trusted.digest,
        closure=trusted.closure_digest,
    )


def list_versions(policy: ChannelPolicy, *, name: str, kind: str | None = None) -> tuple[str, ...]:
    """List active exact versions; this is discovery only, never a resolution."""
    channel = _channel_dir(policy)
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ChannelError("artifact name is not a plain file name")
    if kind is not None and kind not in _KINDS:
        raise ChannelError("unsupported artifact kind")
    with _connection(channel, create=False) as connection:
        if kind is None:
            rows = connection.execute(
                "SELECT version FROM artifact WHERE name = ? AND state = 'active'", (name,)
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT version FROM artifact WHERE name = ? AND kind = ? AND state = 'active'",
                (name, kind),
            ).fetchall()
    return tuple(sorted(str(row["version"]) for row in rows))


def pull(
    policy: ChannelPolicy,
    trust: TrustPolicy,
    ref: ArtifactRef,
    *,
    destination: Path | None = None,
) -> PulledArtifact:
    """Return one artifact only when index, payload and trust agree exactly."""
    channel = _channel_dir(policy)
    _check_ref(ref)
    trusted = trust.find(ref)
    with _connection(channel, create=False) as connection:
        connection.execute("BEGIN")
        try:
            row = connection.execute(
                "SELECT * FROM artifact WHERE kind = ? AND name = ? AND version = ?",
                ref.key,
            ).fetchone()
            if row is None:
                raise ArtifactUnavailable("no admitted artifact for that exact version")
            if (
                row["digest"] != trusted.digest
                or row["closure_digest"] != trusted.closure_digest
                or row["revision"] != trusted.revision
            ):
                raise TrustViolation("channel index disagrees with the external trust source")
            provenance = _parse_provenance(str(row["provenance"]))
            blob = channel / str(row["blob"])
            if not blob.resolve().is_relative_to(channel.resolve()):
                raise TrustViolation("stored blob path leaves the channel")
            _admit(blob, provenance, trusted)
            data = blob.read_bytes()
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    path = blob
    if destination is not None:
        target = destination.resolve()
        if not target.is_relative_to(policy.workspace.resolve()):
            raise ChannelBoundary("pull destination leaves the authorized workspace")
        path = _write_destination(target, blob.name, data, provenance)
    return PulledArtifact(
        ref=ref,
        revision=str(row["revision"]),
        path=path,
        provenance=provenance,
        digest=str(row["digest"]),
        closure=tuple(provenance.closure),
    )


def _write_destination(
    directory: Path, filename: str, data: bytes, provenance: ArtifactProvenance
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    _write_once(target, data)
    record = json.dumps(provenance.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    _write_once(directory / f"{filename}.provenance.json", record)
    return target


def _write_once(path: Path, data: bytes) -> None:
    if path.exists():
        if digest_path(path) != digest_bytes(data):
            raise ArtifactUnavailable("pull destination already holds different bytes")
        return
    with path.open("xb") as stream:
        stream.write(data)


def _change_state(
    policy: ChannelPolicy,
    ref: ArtifactRef,
    principal: str,
    credential: str,
    *,
    action: str,
) -> ChannelReceipt:
    channel = _channel_dir(policy)
    _check_ref(ref)
    _authorize(policy, principal, credential)
    with _connection(channel, create=False) as connection, _write_transaction(connection):
        row = connection.execute(
            "SELECT revision, digest, closure_digest, state FROM artifact "
            "WHERE kind = ? AND name = ? AND version = ?",
            ref.key,
        ).fetchone()
        if row is None:
            raise ArtifactUnavailable("no admitted artifact for that exact version")
        if action == "retire":
            connection.execute(
                "UPDATE artifact SET state = 'retired' WHERE kind = ? AND name = ? AND version = ?",
                ref.key,
            )
            state = "retired"
        else:
            connection.execute(
                "INSERT OR IGNORE INTO retention (kind, name, version, retained_at) "
                "VALUES (?, ?, ?, ?)",
                (*ref.key, _now()),
            )
            state = "retained"
        _record_event(connection, actor=principal, action=action, ref=ref, detail=state)
    return _receipt(
        policy=policy,
        action=action,
        state=state,
        actor=principal,
        ref=ref,
        revision=str(row["revision"]),
        digest=str(row["digest"]),
        closure=str(row["closure_digest"]),
    )


def retire(
    policy: ChannelPolicy,
    ref: ArtifactRef,
    *,
    principal: str,
    credential: str,
) -> ChannelReceipt:
    """Hide a version from discovery without deleting its pinned bytes."""
    return _change_state(policy, ref, principal, credential, action="retire")


def retain(
    policy: ChannelPolicy,
    ref: ArtifactRef,
    *,
    principal: str,
    credential: str,
) -> ChannelReceipt:
    """Protect an exact version from any later retention prune."""
    return _change_state(policy, ref, principal, credential, action="retain")


def prune(
    policy: ChannelPolicy,
    *,
    principal: str,
    credential: str,
    pinned: Iterable[ArtifactRef] = (),
) -> tuple[ChannelReceipt, ...]:
    """Remove only retired versions that are neither retained nor pinned.

    Pinned references are supplied by the caller at prune time; they are not
    inferred from a moving default. Blobs are unlinked only after no index row
    refers to their digest.
    """
    channel = _channel_dir(policy)
    _authorize(policy, principal, credential)
    protected = {ref.key for ref in pinned}
    for ref in pinned:
        _check_ref(ref)
    removed: list[ChannelReceipt] = []
    with _connection(channel, create=False) as connection, _write_transaction(connection):
        retained = {
            (str(row["kind"]), str(row["name"]), str(row["version"]))
            for row in connection.execute("SELECT kind, name, version FROM retention")
        }
        rows = connection.execute("SELECT * FROM artifact WHERE state = 'retired'").fetchall()
        for row in rows:
            key = (str(row["kind"]), str(row["name"]), str(row["version"]))
            if key in protected or key in retained:
                continue
            connection.execute(
                "DELETE FROM artifact WHERE kind = ? AND name = ? AND version = ?", key
            )
            connection.execute(
                "DELETE FROM retention WHERE kind = ? AND name = ? AND version = ?", key
            )
            _record_event(
                connection,
                actor=principal,
                action="prune",
                ref=ArtifactRef(*key),
                detail="removed",
            )
            removed.append(
                _receipt(
                    policy=policy,
                    action="prune",
                    state="pruned",
                    actor=principal,
                    ref=ArtifactRef(*key),
                    revision=str(row["revision"]),
                    digest=str(row["digest"]),
                    closure=str(row["closure_digest"]),
                )
            )
        for row in rows:
            key = (str(row["kind"]), str(row["name"]), str(row["version"]))
            if key in protected or key in retained:
                continue
            blob = channel / str(row["blob"])
            still_used = connection.execute(
                "SELECT 1 FROM artifact WHERE blob = ? LIMIT 1", (str(row["blob"]),)
            ).fetchone()
            if still_used is None:
                blob.unlink(missing_ok=True)
    return tuple(removed)


__all__ = [
    "ArtifactRef",
    "ArtifactUnavailable",
    "CHANNEL_FORMAT",
    "ChannelBoundary",
    "ChannelError",
    "ChannelPolicy",
    "ChannelReceipt",
    "ImmutableVersion",
    "LatestRefused",
    "PublishDenied",
    "PulledArtifact",
    "RECEIPT_FORMAT",
    "TrustPolicy",
    "TrustedArtifact",
    "TrustViolation",
    "closure_digest",
    "list_versions",
    "prune",
    "publish",
    "pull",
    "retain",
    "retire",
]
