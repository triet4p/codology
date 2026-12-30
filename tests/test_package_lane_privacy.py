"""Value-free manifest digests in package verification diagnostics and CLI JSON."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import traceback
from pathlib import Path
from types import MappingProxyType

import pytest

from codology.author import generate_api, package_verify
from codology.author.package_verify import (
    MANIFEST_NAME,
    PackageManifest,
    PackageVerifyError,
    build_manifest,
    check_protected_files,
    verify_package,
)
from tests.test_package_lane import (
    CODEC_IR,
    ROOT,
    _generate,  # pyright: ignore[reportPrivateUsage]
    _snapshot,  # pyright: ignore[reportPrivateUsage]
    _verify,  # pyright: ignore[reportPrivateUsage]
)

_SECRET = "SECRET_MANIFEST_VALUE_9F3A"
_SECRET_PATH = "/private/customer/secret"
_LOWER_SECRET = "secret_manifest_value"
_RELATIVE = "src/types.rs"


def _package() -> generate_api.GeneratedPackage:
    return generate_api.generate_package(CODEC_IR.read_bytes(), target="rust")


def _write_package(directory: Path, package: generate_api.GeneratedPackage) -> None:
    for relative, content in package.files.items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _assert_no_secret(error: PackageVerifyError, secret: str) -> None:
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    assert error.__cause__ is None
    assert error.__context__ is None
    assert secret not in formatted
    assert secret not in error.diagnostic.to_json().decode("utf-8")
    assert secret not in str(error)


def _manifest_with(package: generate_api.GeneratedPackage, **changes: object) -> dict[str, object]:
    document = build_manifest(package).to_dict()
    document.update(changes)
    return document


def _manifest_file_with_value(value: str) -> dict[str, object]:
    package = _package()
    files = dict(build_manifest(package).files)
    files[_RELATIVE] = value
    return _manifest_with(package, files=files)


@pytest.mark.parametrize(
    ("document", "secret", "reason"),
    [
        (_manifest_file_with_value(_SECRET), _SECRET, "invalid_file_digests"),
        (_manifest_file_with_value(_SECRET_PATH), _SECRET_PATH, "invalid_file_digests"),
        (_manifest_with(_package(), package_digest=_SECRET), _SECRET, "invalid_package_digest"),
        (
            _manifest_with(_package(), metadata={**_package().metadata.to_dict(), _SECRET: "x"}),
            _SECRET,
            "invalid_metadata",
        ),
        (
            _manifest_with(
                _package(), metadata={**_package().metadata.to_dict(), _LOWER_SECRET: "x"}
            ),
            _LOWER_SECRET,
            "invalid_metadata",
        ),
    ],
    ids=[
        "secret-file-digest",
        "path-file-digest",
        "secret-package-digest",
        "secret-metadata-key",
        "lowercase-metadata-key",
    ],
)
def test_manifest_load_rejects_unvalidated_strings_without_echo(
    document: dict[str, object], secret: str, reason: str
) -> None:
    with pytest.raises(PackageVerifyError) as raised:
        PackageManifest.from_bytes(json.dumps(document).encode("utf-8"))
    error = raised.value
    assert error.diagnostic.code == "invalid_manifest"
    assert error.diagnostic.details == {"reason": reason}
    _assert_no_secret(error, secret)


@pytest.mark.parametrize("value", [_SECRET, _SECRET_PATH], ids=["secret", "absolute-path"])
def test_direct_check_protected_files_fails_closed_on_malformed_recorded_value(
    tmp_path: Path, value: str
) -> None:
    package = _package()
    _write_package(tmp_path, package)
    valid = build_manifest(package)
    malformed = dataclasses.replace(
        valid, files=MappingProxyType({**valid.files, _RELATIVE: value})
    )
    before = _snapshot(tmp_path)

    with pytest.raises(PackageVerifyError) as raised:
        check_protected_files(tmp_path, package, malformed)

    error = raised.value
    diagnostic = error.diagnostic
    assert diagnostic.code == "generated_file_modified"
    assert diagnostic.path == _RELATIVE
    assert diagnostic.details == {
        "reason": "malformed_recorded_digest",
        "actual_sha256": hashlib.sha256(package.files[_RELATIVE]).hexdigest(),
    }
    assert "expected_sha256" not in diagnostic.details
    _assert_no_secret(error, value)
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(
    ("document", "secret", "reason"),
    [
        (_manifest_file_with_value(_SECRET), _SECRET, "invalid_file_digests"),
        (_manifest_file_with_value(_SECRET_PATH), _SECRET_PATH, "invalid_file_digests"),
        (_manifest_with(_package(), package_digest=_SECRET), _SECRET, "invalid_package_digest"),
        (
            _manifest_with(_package(), metadata={**_package().metadata.to_dict(), _SECRET: "x"}),
            _SECRET,
            "invalid_metadata",
        ),
        (
            _manifest_with(
                _package(), metadata={**_package().metadata.to_dict(), _LOWER_SECRET: "x"}
            ),
            _LOWER_SECRET,
            "invalid_metadata",
        ),
    ],
    ids=[
        "secret-file-digest",
        "path-file-digest",
        "secret-package-digest",
        "secret-metadata-key",
        "lowercase-metadata-key",
    ],
)
def test_cli_json_never_echoes_malformed_manifest_values(
    tmp_path: Path, document: dict[str, object], secret: str, reason: str
) -> None:
    seeded = _generate(CODEC_IR, "rust", tmp_path, "--manifest", MANIFEST_NAME)
    assert seeded.returncode == 0, seeded.stderr
    manifest_path = tmp_path / MANIFEST_NAME
    manifest_path.write_bytes(json.dumps(document).encode("utf-8"))
    before = _snapshot(tmp_path)

    result = _generate(CODEC_IR, "rust", tmp_path, "--manifest", MANIFEST_NAME)
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["code"] == "invalid_manifest"
    assert payload["details"] == {"reason": reason}
    assert secret.encode("utf-8") not in result.stdout
    assert secret.encode("utf-8") not in result.stderr
    assert _snapshot(tmp_path) == before

    verified = _verify(CODEC_IR, "rust", tmp_path, "--manifest", MANIFEST_NAME)
    assert verified.returncode == 2
    verified_payload = json.loads(verified.stdout)
    assert verified_payload["code"] == "invalid_manifest"
    assert verified_payload["details"] == {"reason": reason}
    assert secret.encode("utf-8") not in verified.stdout
    assert secret.encode("utf-8") not in verified.stderr
    assert _snapshot(tmp_path) == before


def test_verify_package_tokenizes_malformed_direct_package_digest(tmp_path: Path) -> None:
    package = _package()
    _write_package(tmp_path, package)
    manifest = dataclasses.replace(build_manifest(package), package_digest=_SECRET)

    verification = verify_package(package, tmp_path, manifest)
    assert verification.recorded_digest == "<invalid>"
    assert _SECRET not in verification.to_json().decode("utf-8")


def test_verify_package_tokenizes_unknown_direct_metadata_keys(tmp_path: Path) -> None:
    package = _package()
    _write_package(tmp_path, package)
    valid = build_manifest(package)
    manifest = dataclasses.replace(
        valid, metadata=MappingProxyType({**valid.metadata, _LOWER_SECRET: "x"})
    )

    verification = verify_package(package, tmp_path, manifest)
    assert verification.stale is True
    assert verification.changed_metadata == ("<invalid>",)
    assert _LOWER_SECRET not in verification.to_json().decode("utf-8")


def test_direct_package_verification_replace_tokenizes_digest_and_metadata_keys(
    tmp_path: Path,
) -> None:
    package = _package()
    _write_package(tmp_path, package)
    verification = verify_package(package, tmp_path, build_manifest(package))
    replaced = dataclasses.replace(
        verification,
        expected_digest=_SECRET,
        recorded_digest=_SECRET_PATH,
        changed_metadata=(_LOWER_SECRET, "options"),
    )
    assert replaced.expected_digest == "<invalid>"
    assert replaced.recorded_digest == "<invalid>"
    assert replaced.changed_metadata == ("<invalid>", "options")
    rendered = replaced.to_json().decode("utf-8")
    for value in (_SECRET, _SECRET_PATH, _LOWER_SECRET):
        assert value not in rendered
        assert value not in repr(replaced)


def test_verify_package_preserves_canonical_metadata_diff_keys(tmp_path: Path) -> None:
    package = _package()
    _write_package(tmp_path, package)
    valid = build_manifest(package)
    manifest = dataclasses.replace(
        valid, metadata=MappingProxyType({**valid.metadata, "options": {"changed": True}})
    )

    verification = verify_package(package, tmp_path, manifest)
    assert verification.stale is True
    assert verification.changed_metadata == ("options",)


def test_genuine_digest_mismatch_preserves_expected_and_actual_contract(tmp_path: Path) -> None:
    seeded = _generate(CODEC_IR, "rust", tmp_path, "--manifest", MANIFEST_NAME)
    assert seeded.returncode == 0, seeded.stderr
    manifest = package_verify.load_manifest(tmp_path / MANIFEST_NAME)
    expected = manifest.files[_RELATIVE]
    target = tmp_path / _RELATIVE
    target.write_bytes(target.read_bytes() + b"// local edit\n")
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    before = _snapshot(tmp_path)

    with pytest.raises(PackageVerifyError) as raised:
        check_protected_files(tmp_path, _package(), manifest)
    assert raised.value.diagnostic.code == "generated_file_modified"
    assert raised.value.diagnostic.details == {
        "expected_sha256": expected,
        "actual_sha256": actual,
    }

    result = _generate(CODEC_IR, "rust", tmp_path, "--manifest", MANIFEST_NAME)
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["code"] == "generated_file_modified"
    assert payload["path"] == _RELATIVE
    assert payload["details"] == {"expected_sha256": expected, "actual_sha256": actual}
    assert _snapshot(tmp_path) == before
    assert not [item for item in (ROOT / ".tmp").rglob(".codology-generate-*")]
