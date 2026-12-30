"""Value-free reader errors from directly callable author generators."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import dataclasses
import json
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from codology.author import cli, generate_api, package_verify, testkit
from codology.author.name_mapping import NameConflictError, NameMappingError
from codology.author.rust_codec_gen import (
    generate_rust_codec_module,
    generate_rust_codec_package,
)
from codology.author.rust_type_model_gen import (
    checked_source,
    generate_rust_type_model,
)
from codology.author.ts_codec_gen import (
    generate_ts_codec_module,
    generate_ts_codec_package,
)
from codology.author.ts_type_model_gen import generate_ts_type_model
from codology.model.structural_ir import StructuralIrError
from tests.test_compiler_cli import SCALARS_IR

ROOT = Path(__file__).resolve().parents[1]
READER_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"

_DUPLICATE_SECRET = "SECRET_EXPECTED_9F3A"
_DISCRIMINATOR_SECRET = "SECRET_DISCRIMINATOR_7B2E"

_ENTRY_POINTS: dict[str, Callable[[Any], Any]] = {
    "rust_type_model": generate_rust_type_model,
    "ts_type_model": generate_ts_type_model,
    "rust_codec_module": generate_rust_codec_module,
    "ts_codec_module": generate_ts_codec_module,
    "rust_codec_package": generate_rust_codec_package,
    "ts_codec_package": generate_ts_codec_package,
    "checked_source": checked_source,
}

_NAMING_ENTRY_POINTS: dict[str, tuple[str, Callable[[Any], Any]]] = {
    "rust_type_model": ("rust", generate_rust_type_model),
    "ts_type_model": ("typescript", generate_ts_type_model),
    "rust_codec_module": ("rust", generate_rust_codec_module),
    "ts_codec_module": ("typescript", generate_ts_codec_module),
    "rust_codec_package": ("rust", generate_rust_codec_package),
    "ts_codec_package": ("typescript", generate_ts_codec_package),
}


def _base_document() -> dict[str, Any]:
    return json.loads(READER_FIXTURE.read_text(encoding="utf-8"))


def _secret_cases() -> list[tuple[str, dict[str, Any], str, str, str, str, str]]:
    duplicate = _base_document()
    duplicate["modules"][0]["version"] = _DUPLICATE_SECRET
    later_module = copy.deepcopy(duplicate["modules"][0])
    later_module["version"] = "1.0.0"
    duplicate["modules"].append(later_module)

    discriminator = _base_document()
    discriminator["objectTypes"][0]["fields"][0]["type"]["kind"] = _DISCRIMINATOR_SECRET

    return [
        (
            "duplicate_module_secret_prior_version",
            duplicate,
            _DUPLICATE_SECRET,
            "duplicate_identity",
            "/modules/1/identity",
            "str",
            "str",
        ),
        (
            "invalid_field_discriminator_secret",
            discriminator,
            _DISCRIMINATOR_SECRET,
            "invalid_document",
            "/objectTypes/0/fields/0/type/kind",
            "tuple",
            "str",
        ),
    ]


def _as_source(document: Mapping[str, Any], shape: str) -> Any:
    if shape == "mapping":
        return document
    text = json.dumps(document, ensure_ascii=False)
    return text if shape == "text" else text.encode("utf-8")


def _exposed_text(error: BaseException) -> list[str]:
    texts = [str(error)]
    for name, value in vars(error).items():
        texts.append(f"{name}={value!r}")
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            texts.append(repr(dataclasses.asdict(value)))
    if error.__cause__ is not None:
        texts.append(str(error.__cause__))
    if error.__context__ is not None:
        texts.append(str(error.__context__))
    return texts


def _chain_texts(error: BaseException) -> list[str]:
    """Collect message, attribute and diagnostic text across __cause__ and __context__."""
    texts: list[str] = []
    seen: set[int] = set()
    stack: list[BaseException] = [error]
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        texts.append(str(current))
        texts.append(repr(vars(current)))
        diagnostic = getattr(current, "diagnostic", None)
        if diagnostic is not None and hasattr(diagnostic, "to_json"):
            texts.append(repr(diagnostic.to_json()))
        if current.__cause__ is not None:
            stack.append(current.__cause__)
        if current.__context__ is not None:
            stack.append(current.__context__)
    return texts


def _assert_clean_chain(error: BaseException, secret: str, label: object) -> None:
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    assert error.__cause__ is None, label
    assert error.__context__ is None, label
    assert secret not in formatted, label
    assert "SECRET_" not in formatted, label
    for text in _chain_texts(error):
        assert secret not in text, label
        assert "SECRET_" not in text, label


@pytest.mark.parametrize("entry_name", sorted(_ENTRY_POINTS))
@pytest.mark.parametrize("shape", ["mapping", "text", "bytes"])
@pytest.mark.parametrize(
    "case_id,document,secret,code,path,expected_token,actual_token",
    _secret_cases(),
    ids=[case[0] for case in _secret_cases()],
)
def test_direct_generator_reader_errors_are_value_free(
    entry_name: str,
    shape: str,
    case_id: str,
    document: dict[str, Any],
    secret: str,
    code: str,
    path: str,
    expected_token: str,
    actual_token: str,
) -> None:
    entry = _ENTRY_POINTS[entry_name]
    source = _as_source(document, shape)
    with pytest.raises(StructuralIrError) as raised:
        entry(source)

    error = raised.value
    assert error.code == code, case_id
    assert error.path == path, case_id
    assert error.expected == expected_token, case_id
    assert error.actual == actual_token, case_id
    assert error.identity is None and error.version is None, case_id
    assert error.kind is None and error.owner is None, case_id
    assert all(secret not in text for text in _exposed_text(error)), (entry_name, shape, case_id)
    assert all("SECRET_" not in text for text in _exposed_text(error)), (entry_name, shape, case_id)
    _assert_clean_chain(error, secret, (entry_name, shape, case_id))


@pytest.mark.parametrize("entry_name", sorted(_ENTRY_POINTS))
def test_direct_generators_accept_valid_reader_document(entry_name: str) -> None:
    _ENTRY_POINTS[entry_name](_base_document())


@pytest.mark.parametrize(
    "case_id,document,secret,code,path,expected_token,actual_token",
    _secret_cases(),
    ids=[case[0] for case in _secret_cases()],
)
def test_generate_package_preserves_value_free_reader_diagnostics(
    case_id: str,
    document: dict[str, Any],
    secret: str,
    code: str,
    path: str,
    expected_token: str,
    actual_token: str,
) -> None:
    for target in ("rust", "typescript"):
        with pytest.raises(generate_api.GenerateError) as raised:
            generate_api.generate_package(document, target=target)
        diagnostic = raised.value.diagnostic
        assert diagnostic.code == "invalid_ir", (case_id, target)
        assert diagnostic.path == path, (case_id, target)
        assert diagnostic.details["reader_code"] == code, (case_id, target)
        assert diagnostic.details["expected"] == expected_token, (case_id, target)
        assert diagnostic.details["actual"] == actual_token, (case_id, target)
        assert secret not in diagnostic.to_json().decode("utf-8"), (case_id, target)


@pytest.mark.parametrize("target", ["rust", "typescript"])
@pytest.mark.parametrize("shape", ["mapping", "text", "bytes"])
@pytest.mark.parametrize(
    "case_id,document,secret,code,path,expected_token,actual_token",
    _secret_cases(),
    ids=[case[0] for case in _secret_cases()],
)
def test_generate_package_traceback_has_no_chained_reader_values(
    target: str,
    shape: str,
    case_id: str,
    document: dict[str, Any],
    secret: str,
    code: str,
    path: str,
    expected_token: str,
    actual_token: str,
) -> None:
    with pytest.raises(generate_api.GenerateError) as raised:
        generate_api.generate_package(_as_source(document, shape), target=target)

    error = raised.value
    diagnostic = error.diagnostic
    assert diagnostic.code == "invalid_ir", (case_id, target, shape)
    assert diagnostic.path == path, (case_id, target, shape)
    assert diagnostic.details["reader_code"] == code, (case_id, target, shape)
    assert secret not in diagnostic.to_json().decode("utf-8"), (case_id, target, shape)
    _assert_clean_chain(error, secret, (case_id, target, shape))


@pytest.mark.parametrize("entry_name", sorted(_ENTRY_POINTS))
def test_direct_generator_invalid_utf8_has_no_chained_bytes(entry_name: str) -> None:
    secret = "SECRET_UTF8_7C1E"
    with pytest.raises(StructuralIrError) as raised:
        _ENTRY_POINTS[entry_name](b'{"bad": "\xff' + secret.encode("ascii") + b'"}')

    error = raised.value
    assert error.code == "invalid_json"
    _assert_clean_chain(error, secret, entry_name)


@pytest.mark.parametrize(
    "target,backend_attribute,backend_function",
    [
        ("rust", "rust_codec_gen", "generate_rust_codec_package"),
        ("typescript", "ts_codec_gen", "generate_ts_codec_package"),
    ],
)
def test_generation_failed_traceback_suppresses_backend_field_values(
    monkeypatch: pytest.MonkeyPatch,
    target: str,
    backend_attribute: str,
    backend_function: str,
) -> None:
    secret = "SECRET_FIELD_7C1E"
    document = _base_document()
    document["objectTypes"][0]["fields"][0]["name"] = secret

    def reject_field(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise RuntimeError(f"backend rejected sensitive field {secret!r}")

    monkeypatch.setattr(getattr(generate_api, backend_attribute), backend_function, reject_field)
    with pytest.raises(generate_api.GenerateError) as raised:
        generate_api.generate_package(document, target=target)

    error = raised.value
    assert error.diagnostic.code == "generation_failed"
    assert error.diagnostic.stage == "generation"
    assert error.diagnostic.details == {"backend": target, "backend_error_type": "RuntimeError"}
    assert secret not in error.diagnostic.to_json().decode("utf-8")
    _assert_clean_chain(error, secret, target)


def test_package_verify_chains_are_value_free(tmp_path: Path) -> None:
    secret = "SECRET_MANIFEST_6D2B"
    raw = b'{"bad": "\xff' + secret.encode("ascii") + b'"}'
    with pytest.raises(package_verify.PackageVerifyError) as raised:
        package_verify.PackageManifest.from_bytes(raw)
    assert raised.value.diagnostic.details == {"reason": "invalid_json"}
    _assert_clean_chain(raised.value, secret, "from_bytes")

    path = tmp_path / f"missing-{secret}.json"
    with pytest.raises(package_verify.PackageVerifyError) as raised:
        package_verify.load_manifest(path)
    assert raised.value.diagnostic.details == {"reason": "read_failed"}
    _assert_clean_chain(raised.value, secret, "load_manifest")


def test_cli_model_load_chain_is_value_free(tmp_path: Path) -> None:
    secret = "SECRET_MODEL_IMPORT_8A4C"
    model_file = tmp_path / "model.py"
    model_file.write_text(f'raise RuntimeError("{secret}")\n', encoding="utf-8")
    with pytest.raises(cli._ModelLoadError) as raised:
        cli._load_model(model_file)
    assert "RuntimeError" in str(raised.value)
    _assert_clean_chain(raised.value, secret, "cli._load_model")


def test_testkit_unexpected_exception_chain_is_value_free() -> None:
    secret = "SECRET_TESTKIT_3F9A"

    def fail() -> None:
        raise RuntimeError(secret)

    with pytest.raises(testkit.AuthorCheckError) as raised:
        testkit.check_raises(ValueError, fail, "probe")
    _assert_clean_chain(raised.value, secret, "testkit.check_raises")


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_backend_error_paths_never_interpolate_field_name_values(target: str) -> None:
    secret_ratio = "secret_customer_ratio_9f3a"
    secret_digest = "secret_customer_digest_9f3a"
    document = json.loads(SCALARS_IR.read_text(encoding="utf-8"))
    for field in document["objectTypes"][0]["fields"]:
        if field["name"] == "ratio":
            field["name"] = secret_ratio
        elif field["name"] == "digest":
            field["name"] = secret_digest

    with pytest.raises(generate_api.GenerateError) as raised:
        generate_api.generate_package(document, target=target)

    error = raised.value
    diagnostic = error.diagnostic
    assert diagnostic.code == "generation_failed"
    assert diagnostic.stage == "generation"
    assert diagnostic.details["backend_code"] == "unsupported_scalar"
    assert diagnostic.path is not None and diagnostic.path.startswith("/objectTypes/")
    node: Any = document
    for segment in diagnostic.path[1:].split("/"):
        node = node[int(segment)] if segment.isdigit() else node[segment]
    assert node["name"] in (secret_ratio, secret_digest)
    for secret in (secret_ratio, secret_digest):
        assert secret not in str(error)
        assert secret not in repr(vars(error))
        assert secret not in diagnostic.to_json().decode("utf-8")
    _assert_clean_chain(error, secret_digest, target)


@pytest.mark.parametrize(
    "path,accepted",
    [
        ("/objectTypes/0/fields/7", True),
        ("/objectTypes/0/links/2", True),
        ("/values/1/fields/0/type/fields/3", True),
        ("", True),
        ("/fields/7", False),
        ("/objectTypes/0/fields/٤٢", False),
        ("/objectTypes/0/fields/²", False),
        ("/objectTypes/0/fields/00", False),
        ("/objectTypes/0/SECRET_POINTER_9D81", False),
        ("$['objectTypes'][0]", False),
    ],
)
def test_backend_path_boundary_accepts_only_canonical_schema_pointers(
    path: str, accepted: bool
) -> None:
    assert (generate_api._safe_backend_path(path) == path) is accepted


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_generation_error_boundary_drops_value_bearing_backend_paths(
    monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    secret = "SECRET_BACKEND_PATH_5C2A"
    attribute, method = (
        ("rust_codec_gen", "generate_rust_codec_package")
        if target == "rust"
        else ("ts_codec_gen", "generate_ts_codec_package")
    )

    class ValuePathBackendError(RuntimeError):
        code = "unsupported_scalar"
        path = f"/fields/{secret}"

    def fail_with_value_path(*_args: object, **_kwargs: object) -> dict[str, str]:
        raise ValuePathBackendError(f"backend rejected {secret!r}")

    monkeypatch.setattr(getattr(generate_api, attribute), method, fail_with_value_path)
    with pytest.raises(generate_api.GenerateError) as raised:
        generate_api.generate_package(_base_document(), target=target)

    error = raised.value
    assert error.diagnostic.code == "generation_failed"
    assert error.diagnostic.details["backend_code"] == "unsupported_scalar"
    assert error.diagnostic.path is None
    _assert_clean_chain(error, secret, target)


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_unknown_member_key_pointer_keeps_key_and_excludes_distinct_scalar(target: str) -> None:
    key_location = "KEY_LOCATION_45A"
    scalar_secret = "SECRET_SCALAR_93B"
    document = json.loads(READER_FIXTURE.read_text(encoding="utf-8"))
    document[key_location] = scalar_secret

    with pytest.raises(generate_api.GenerateError) as raised:
        generate_api.generate_package(document, target=target)

    error = raised.value
    diagnostic = error.diagnostic
    assert diagnostic.code == "invalid_ir"
    assert diagnostic.path == f"/{key_location}"
    assert scalar_secret not in str(error)
    assert scalar_secret not in repr(vars(error))
    assert scalar_secret not in diagnostic.to_json().decode("utf-8")
    _assert_clean_chain(error, scalar_secret, target)


def _naming_cases() -> list[tuple[str, dict[str, Any], str, str]]:
    digit = _base_document()
    digit_secret = "SECRET_DIGIT_5B1C"
    digit["objectTypes"][0]["fields"][0]["name"] = f"9{digit_secret}"

    collision = _base_document()
    collide_secret = "SECRET_COLLIDE_2D9A"
    template = collision["objectTypes"][0]["fields"][0]
    first = copy.deepcopy(template)
    first["name"] = f"{collide_secret}-x"
    second = copy.deepcopy(template)
    second["name"] = f"{collide_secret}_x"
    collision["objectTypes"][0]["fields"].extend([first, second])
    return [
        ("digit_leading_member", digit, digit_secret, "invalid_member_name"),
        ("normalization_collision", collision, collide_secret, "name_mapping_error"),
    ]


@pytest.mark.parametrize("entry_name", sorted(_NAMING_ENTRY_POINTS))
@pytest.mark.parametrize(
    "case_id,document,secret,code", _naming_cases(), ids=[case[0] for case in _naming_cases()]
)
def test_direct_generator_naming_errors_are_value_free(
    entry_name: str, case_id: str, document: dict[str, Any], secret: str, code: str
) -> None:
    target, entry = _NAMING_ENTRY_POINTS[entry_name]
    with pytest.raises(NameMappingError) as raised:
        entry(document)

    error = raised.value
    label = (entry_name, case_id)
    assert error.code == code, label
    assert error.path is None, label
    assert all("SECRET_" not in text for text in _exposed_text(error)), label
    _assert_clean_chain(error, secret, label)
    if case_id == "normalization_collision":
        assert isinstance(error, NameConflictError), label
        assert error.conflict.target == target, label
        assert error.conflict.category == "field", label
        assert len(error.conflict.sources) >= 2, label
        assert all(
            all("SECRET_" not in str(value) for value in dataclasses.astuple(source))
            for source in error.conflict.sources
        ), label
