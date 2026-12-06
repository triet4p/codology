"""Focused checks for checkout-free resolution of pinned revisions."""

from __future__ import annotations

import io
import json
import sqlite3
import tarfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from zipfile import ZipFile

import pytest

from codology.artifacts.build import (
    ONTOLOGY,
    PROVENANCE_FORMAT,
    WHEEL,
    ArtifactProvenance,
    PinnedComponent,
    archive_files,
    digest_path,
    write_provenance,
)
from codology.artifacts.channel import (
    ArtifactRef,
    ChannelPolicy,
    TrustedArtifact,
    TrustPolicy,
    publish,
)
from codology.artifacts.revision_resolution import (
    ArtifactMissing,
    ChannelSource,
    ClosureMismatch,
    Compatibility,
    IncompatibleBinding,
    LogicComponent,
    MissingComponent,
    MovingVersion,
    PinDrift,
    ResolutionPolicy,
    ResolvedRevision,
    RevisionCatalog,
    RevisionPin,
    RevisionRecord,
    UnknownRevision,
    WrongBytes,
    decode_pin,
    encode_pin,
    resolve,
    run_resolved,
)


def _digits(char: str) -> str:
    return "sha256:" + char * 64


def _logic(version: str, seed: str) -> tuple[LogicComponent, ...]:
    base = ord(seed)
    return (
        LogicComponent("app.handler", version, "root", _digits(chr(base))),
        LogicComponent("app.behavior", version, "child", _digits(chr(base + 1))),
        LogicComponent("app.primitives", version, "effect", _digits(chr(base + 2))),
    )


def _artifact(
    root: Path,
    kind: str,
    name: str,
    version: str,
    revision: str,
    closure: tuple[PinnedComponent, ...],
) -> tuple[Path, Path]:
    directory = root / "build"
    directory.mkdir(parents=True, exist_ok=True)
    if kind == WHEEL:
        path = directory / f"{name}-{version}-py3-none-any.whl"
        with ZipFile(path, "w") as archive:
            archive.writestr(
                f"{name}-{version}.dist-info/METADATA",
                f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
            )
    else:
        path = directory / f"{name}-{version}.ontology.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            payload = json.dumps({"format": "codology.ontology/1", "version": version}).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    provenance = ArtifactProvenance(
        PROVENANCE_FORMAT,
        kind,
        name,
        version,
        digest_path(path),
        revision,
        archive_files(path, kind),
        closure,
    )
    record = directory / f"{path.name}.provenance.json"
    write_provenance(record, provenance)
    return path, record


@dataclass(frozen=True, slots=True)
class _Fixture:
    workspace: Path
    channel: str
    policy: ResolutionPolicy
    catalog: RevisionCatalog
    records: tuple[RevisionRecord, ...]


@pytest.fixture
def fixture(tmp_path: Path) -> _Fixture:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    channel = "channel"
    specs = (
        ("rev-a", "0.1.0", "1.0.0", "a", Compatibility("m1", "s1", "c1")),
        ("rev-b", "0.2.0", "2.0.0", "b", Compatibility("m1", "s2", "c1")),
    )
    published: list[tuple[ArtifactRef, Path, Path, ArtifactProvenance]] = []
    records: list[RevisionRecord] = []
    logic_sets: dict[str, tuple[LogicComponent, ...]] = {}
    for revision, package_version, ontology_version, char, compatibility in specs:
        dependency = (PinnedComponent("dep", "1.0.0", "dependency", _digits("d")),)
        wheel_path, wheel_record = _artifact(
            workspace, WHEEL, "codology", package_version, revision, dependency
        )
        wheel = ArtifactProvenance.from_dict(json.loads(wheel_record.read_text(encoding="utf-8")))
        logic = _logic(package_version, char)
        logic_sets[revision] = logic
        ontology_closure = (
            PinnedComponent("codology", package_version, "package", wheel.digest),
            *(
                PinnedComponent(item.name, item.version, "definition", item.digest)
                for item in logic
            ),
        )
        ontology_path, ontology_record = _artifact(
            workspace, ONTOLOGY, "codology-ontology", ontology_version, revision, ontology_closure
        )
        ontology = ArtifactProvenance.from_dict(
            json.loads(ontology_record.read_text(encoding="utf-8"))
        )
        published.append(
            (
                ArtifactRef(WHEEL, "codology", package_version),
                wheel_path,
                wheel_record,
                wheel,
            )
        )
        published.append(
            (
                ArtifactRef(ONTOLOGY, "codology-ontology", ontology_version),
                ontology_path,
                ontology_record,
                ontology,
            )
        )
        records.append(
            RevisionRecord(
                revision,
                ArtifactRef(WHEEL, "codology", package_version),
                ArtifactRef(ONTOLOGY, "codology-ontology", ontology_version),
                wheel.digest,
                ontology.digest,
                compatibility,
                logic,
            )
        )

    trust = TrustPolicy(
        tuple(
            TrustedArtifact(ref, item.revision, item.digest, item.closure)
            for ref, _, _, item in published
        )
    )
    channel_policy = ChannelPolicy(workspace, channel, {"publisher": "secret"})
    for ref, path, record, _ in published:
        publish(
            channel_policy,
            trust,
            ref,
            path,
            record,
            principal="publisher",
            credential="secret",
        )

    catalog = RevisionCatalog(tuple(records), "rev-b")
    source = ChannelSource(channel_policy, trust)
    policy = ResolutionPolicy(catalog, Compatibility("m1", "s1", "c1"), source)
    return _Fixture(workspace, channel, policy, catalog, tuple(records))


def _drop_wheel(fixture: _Fixture, version: str) -> None:
    database = fixture.workspace / fixture.channel / "channel.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "DELETE FROM artifact WHERE kind = ? AND name = ? AND version = ?",
            (WHEEL, "codology", version),
        )


def test_resolve_admits_exact_pin_with_verified_closure(fixture: _Fixture) -> None:
    pin = fixture.catalog.pin_for("rev-a")
    record = fixture.catalog.find("rev-a")
    assert record is not None

    resolved = resolve(fixture.policy, pin)

    assert resolved.revision == "rev-a"
    assert resolved.package_version == "0.1.0"
    assert resolved.ontology_version == "1.0.0"
    assert resolved.wheel.digest == record.wheel_digest
    assert resolved.ontology.digest == record.ontology_digest
    assert [item.role for item in resolved.verified] == ["root", "child", "effect"]
    assert resolved.operator_receipt()["components"] == "app.behavior,app.handler,app.primitives"


def test_default_pin_is_for_new_requests_only(fixture: _Fixture) -> None:
    new_request = fixture.catalog.new_request_pin()
    pinned = fixture.catalog.pin_for("rev-a")

    assert new_request.revision == "rev-b"
    resolved = resolve(fixture.policy, pinned)

    assert resolved.revision == pinned.revision
    assert resolved.revision != new_request.revision


@pytest.mark.parametrize("role", ["root", "child", "effect"])
def test_missing_component_fails_closed_with_role_signal(fixture: _Fixture, role: str) -> None:
    record = fixture.catalog.find("rev-a")
    assert record is not None
    logic = tuple(
        LogicComponent("app.absent", item.version, item.role, item.digest)
        if item.role == role
        else item
        for item in record.logic
    )

    with pytest.raises(MissingComponent) as caught:
        resolve(fixture.policy, RevisionPin("rev-a", logic, record.compatibility))

    assert caught.value.code == f"missing_{role}"
    assert "app.absent" in caught.value.operator_line()


def test_wrong_component_bytes_fails_closed(fixture: _Fixture) -> None:
    record = fixture.catalog.find("rev-a")
    assert record is not None
    logic = tuple(
        LogicComponent(item.name, item.version, item.role, _digits("0"))
        if item.role == "effect"
        else item
        for item in record.logic
    )

    with pytest.raises(WrongBytes) as caught:
        resolve(fixture.policy, RevisionPin("rev-a", logic, record.compatibility))

    assert caught.value.code == "wrong_bytes"
    assert caught.value.detail["component"] == "app.primitives"


def test_tampered_stored_artifact_fails_closed(fixture: _Fixture) -> None:
    record = fixture.catalog.find("rev-a")
    assert record is not None
    database = fixture.workspace / fixture.channel / "channel.sqlite3"
    with sqlite3.connect(database) as connection:
        blob = connection.execute(
            "SELECT blob FROM artifact WHERE kind = ? AND name = ? AND version = ?",
            record.wheel.key,
        ).fetchone()[0]
    stored = fixture.workspace / fixture.channel / str(blob)
    stored.write_bytes(stored.read_bytes() + b"tamper")

    with pytest.raises(WrongBytes) as caught:
        resolve(fixture.policy, fixture.catalog.pin_for("rev-a"))

    assert caught.value.code == "wrong_bytes"


def test_extra_stored_component_is_a_closure_mismatch(fixture: _Fixture) -> None:
    original = fixture.catalog.find("rev-a")
    assert original is not None
    extra = LogicComponent("app.extra", "0.1.0", "ontology", _digits("e"))
    changed = replace(original, logic=(*original.logic, extra))
    catalog = RevisionCatalog((changed, *fixture.records[1:]), "rev-b")
    policy = replace(fixture.policy, catalog=catalog)

    with pytest.raises(ClosureMismatch) as caught:
        resolve(policy, fixture.catalog.pin_for("rev-a"))

    assert caught.value.code == "closure_mismatch"


@pytest.mark.parametrize(
    ("axis", "value"),
    [("mapping", "m9"), ("schema", "s9"), ("codec", "c9")],
)
def test_incompatible_axis_fails_closed_before_handler(
    fixture: _Fixture, axis: str, value: str
) -> None:
    active = replace(fixture.policy.active, **{axis: value})
    policy = replace(fixture.policy, active=active)
    calls: list[str] = []

    with pytest.raises(IncompatibleBinding) as caught:
        run_resolved(policy, fixture.catalog.pin_for("rev-a"), _record(calls))

    assert caught.value.code == f"incompatible_{axis}"
    assert calls == []


def test_pin_drift_fails_closed(fixture: _Fixture) -> None:
    record = fixture.catalog.find("rev-a")
    assert record is not None
    pin = RevisionPin("rev-a", record.logic, Compatibility("m9", "s1", "c1"))

    with pytest.raises(PinDrift) as caught:
        resolve(fixture.policy, pin)

    assert caught.value.code == "pin_drift"


def test_moving_version_and_unknown_revision_are_refused(fixture: _Fixture) -> None:
    with pytest.raises(MovingVersion):
        fixture.catalog.pin_for("latest")
    with pytest.raises(UnknownRevision) as caught:
        fixture.catalog.pin_for("rev-missing")
    assert caught.value.code == "unknown_revision"


def test_missing_pinned_artifact_never_falls_back_to_default(fixture: _Fixture) -> None:
    pin = fixture.catalog.pin_for("rev-a")
    assert fixture.catalog.default_revision == "rev-b"
    _drop_wheel(fixture, "0.1.0")
    calls: list[str] = []

    with pytest.raises(ArtifactMissing) as caught:
        run_resolved(fixture.policy, pin, _record(calls))

    assert caught.value.code == "artifact_missing"
    assert caught.value.detail["component"] == "codology"
    assert calls == []


def test_handler_receives_only_the_verified_revision(fixture: _Fixture) -> None:
    seen: list[ResolvedRevision] = []

    def handler(resolved: ResolvedRevision) -> str:
        seen.append(resolved)
        return resolved.package_version

    assert run_resolved(fixture.policy, fixture.catalog.pin_for("rev-a"), handler) == "0.1.0"
    assert len(seen) == 1
    assert seen[0].revision == "rev-a"


def _record(calls: list[str]) -> Callable[[ResolvedRevision], str]:
    def handler(resolved: ResolvedRevision) -> str:
        calls.append(resolved.revision)
        return resolved.revision

    return handler


def test_pin_round_trips_through_the_durable_form(fixture: _Fixture) -> None:
    pin = fixture.catalog.pin_for("rev-a")

    payload = encode_pin(pin)
    decoded = decode_pin(payload)

    assert json.loads(payload) == pin.document()
    assert decoded == pin
    assert decoded is not None
    assert encode_pin(decoded) == payload


def test_tampered_pin_forms_are_refused_without_defaulting(fixture: _Fixture) -> None:
    valid = json.dumps(fixture.catalog.pin_for("rev-a").document())

    def changed(mutate: Callable[[dict[str, object]], None]) -> str:
        copy = json.loads(valid)
        mutate(copy)
        return json.dumps(copy)

    extra = changed(lambda item: item.update({"default": "rev-b"}))
    moving = changed(lambda item: item.update({"revision": "latest"}))
    bad_digest = changed(
        lambda item: item["logic"][0].update({"digest": "sha256:" + "0" * 63})  # type: ignore[index]
    )
    missing_axis = changed(lambda item: item["compatibility"].pop("codec"))  # type: ignore[union-attr]
    wrong_format = changed(lambda item: item.update({"format": "codology.revision-pin/9"}))

    for payload in ("not-json", "{}", extra, moving, bad_digest, missing_axis, wrong_format):
        assert decode_pin(payload) is None
