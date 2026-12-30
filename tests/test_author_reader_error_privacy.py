"""Value-free reader errors from directly callable author generators."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import dataclasses
import hashlib
import json
import traceback
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from codology.author import (
    cli,
    generate_api,
    package_verify,
    rust_domain_gen,
    testkit,
    ts_domain_gen,
)
from codology.author.name_mapping import (
    NameConflictError,
    NameMappingError,
    Target,
    build_name_mapping,
    checked_name_mapping,
    sanitized_name_mapping_error,
)
from codology.author.rust_codec_gen import (
    RustCodecError,
    generate_rust_codec_module,
    generate_rust_codec_package,
)
from codology.author.rust_type_model_gen import (
    RustTypeModelError,
    checked_source,
    generate_rust_type_model,
)
from codology.author.ts_codec_gen import (
    TsCodecError,
    generate_ts_codec_module,
    generate_ts_codec_package,
)
from codology.author.ts_type_model_gen import generate_ts_type_model
from codology.model.structural_ir import StructuralIrError
from tests.test_compiler_cli import SCALARS_IR

ROOT = Path(__file__).resolve().parents[1]
READER_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
MINIMAL_IR = ROOT / "conformance" / "corpus-a" / "ir" / "replenishment.ir.json"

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


def _assert_no_secrets(error: BaseException, secrets: tuple[str, ...], label: object) -> None:
    assert error.__cause__ is None, label
    assert error.__context__ is None, label
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    exposed = "\n".join([formatted, *_chain_texts(error), *(_exposed_text(error))])
    for secret in secrets:
        assert secret not in exposed, (label, secret)


@pytest.mark.parametrize("target", ["rust", "typescript"])
@pytest.mark.parametrize("case", ["digit_leading", "normalization_collision"])
def test_direct_build_name_mapping_errors_are_value_free(target: Target, case: str) -> None:
    secret = "9SECRET_DIRECT_4B7A" if case == "digit_leading" else "SECRET_COLLIDE_4B7A"
    document = _base_document()
    template = document["objectTypes"][0]["fields"][0]
    if case == "digit_leading":
        template["name"] = secret
    else:
        first = copy.deepcopy(template)
        second = copy.deepcopy(template)
        first["name"] = f"{secret}-x"
        second["name"] = f"{secret}_x"
        document["objectTypes"][0]["fields"].extend([first, second])

    with pytest.raises(NameMappingError) as raised:
        build_name_mapping(target, document)

    error = raised.value
    label = (target, case)
    assert error.code == (
        "invalid_member_name" if case == "digit_leading" else "name_mapping_error"
    )
    assert error.path is None, label
    if case == "normalization_collision":
        assert isinstance(error, NameConflictError), label
        assert error.conflict.target == target, label
        assert error.conflict.category == "field", label
        assert len(error.conflict.sources) == 2, label
        assert all(
            all("SECRET_" not in str(value) for value in dataclasses.astuple(source))
            for source in error.conflict.sources
        ), label
    _assert_no_secrets(error, (secret,), label)


@pytest.mark.parametrize("target", ["rust", "typescript"])
@pytest.mark.parametrize("case", ["digit_leading", "normalization_collision"])
def test_checked_name_mapping_wrapper_is_idempotent(target: Target, case: str) -> None:
    secret = "9SECRET_DIRECT_4B7A" if case == "digit_leading" else "SECRET_COLLIDE_4B7A"
    document = _base_document()
    template = document["objectTypes"][0]["fields"][0]
    if case == "digit_leading":
        template["name"] = secret
    else:
        first = copy.deepcopy(template)
        second = copy.deepcopy(template)
        first["name"] = f"{secret}-x"
        second["name"] = f"{secret}_x"
        document["objectTypes"][0]["fields"].extend([first, second])

    with pytest.raises(NameMappingError) as direct:
        build_name_mapping(target, document)
    with pytest.raises(NameMappingError) as wrapped:
        checked_name_mapping(target, document)

    assert type(wrapped.value) is type(direct.value)
    assert str(wrapped.value) == str(direct.value)
    assert wrapped.value.code == direct.value.code
    assert wrapped.value.path == direct.value.path
    if case == "digit_leading":
        assert direct.value.code == "invalid_member_name"
    sanitized = sanitized_name_mapping_error(direct.value)
    assert type(sanitized) is type(direct.value)
    assert str(sanitized) == str(direct.value)
    assert sanitized.code == direct.value.code
    assert sanitized.path == direct.value.path
    if case == "normalization_collision":
        assert isinstance(direct.value, NameConflictError)
        assert isinstance(wrapped.value, NameConflictError)
        assert isinstance(sanitized, NameConflictError)
        assert wrapped.value.conflict == direct.value.conflict
        assert sanitized.conflict == direct.value.conflict
    _assert_no_secrets(wrapped.value, (secret,), (target, case))


def _minimal_document() -> dict[str, Any]:
    return json.loads(MINIMAL_IR.read_text(encoding="utf-8"))


def _historical_error_cases() -> list[tuple[str, dict[str, Any], tuple[str, ...]]]:
    duplicate_version = _minimal_document()
    duplicate_version["objectTypes"].append(
        {
            "identity": "replenishment.product",
            "version": "SECRET_VERSION_8E1F",
            "fields": [],
            "links": [],
        }
    )

    missing_link = _minimal_document()
    product = next(
        item for item in missing_link["objectTypes"] if item["identity"] == "replenishment.product"
    )
    product["links"].append(
        {
            "name": "secret_link_name_8e1f",
            "target": {
                "kind": "ObjectType",
                "identity": "SECRET_MISSING_ID_8E1F",
                "version": "SECRET_TARGET_VERSION_8E1F",
            },
        }
    )

    duplicate_object = _minimal_document()
    duplicate_object["objectTypes"].append(
        {
            "identity": "SECRET_DUPLICATE_ID_8E1F",
            "version": "SECRET_DUPLICATE_VERSION_8E1F",
            "fields": [],
            "links": [],
        }
    )
    duplicate_object["objectTypes"].append(copy.deepcopy(duplicate_object["objectTypes"][-1]))

    type_collision = _minimal_document()
    type_collision["objectTypes"].append(
        {
            "identity": "SECRET_COLLIDE_8E1F.product",
            "version": "1.0.0",
            "fields": [],
            "links": [],
        }
    )

    invalid_name = _minimal_document()
    invalid_name["objectTypes"][0]["fields"][0]["name"] = "9SECRET_FIELD_8E1F"

    unsupported_type = _minimal_document()
    unsupported_type["objectTypes"][0]["fields"][0]["logicalType"] = "SECRET_TYPE_8E1F"

    target_kind = _minimal_document()
    product = next(
        item for item in target_kind["objectTypes"] if item["identity"] == "replenishment.product"
    )
    product["links"][0]["target"]["kind"] = "SECRET_KIND_8E1F"

    canonicalization = _minimal_document()
    canonicalization["SECRET_EXTRA_KEY_8E1F"] = object()

    return [
        ("duplicate_version", duplicate_version, ("SECRET_VERSION_8E1F",)),
        (
            "missing_link",
            missing_link,
            ("secret_link_name_8e1f", "SECRET_MISSING_ID_8E1F", "SECRET_TARGET_VERSION_8E1F"),
        ),
        (
            "duplicate_object",
            duplicate_object,
            ("SECRET_DUPLICATE_ID_8E1F", "SECRET_DUPLICATE_VERSION_8E1F"),
        ),
        ("type_collision", type_collision, ("SECRET_COLLIDE_8E1F",)),
        ("invalid_name", invalid_name, ("SECRET_FIELD_8E1F",)),
        ("unsupported_type", unsupported_type, ("SECRET_TYPE_8E1F",)),
        ("target_kind", target_kind, ("SECRET_KIND_8E1F",)),
        ("canonicalization", canonicalization, ("SECRET_EXTRA_KEY_8E1F",)),
    ]


@pytest.mark.parametrize("generator", ["rust", "typescript"])
@pytest.mark.parametrize(
    "case_id,document,secrets",
    _historical_error_cases(),
    ids=[case[0] for case in _historical_error_cases()],
)
def test_direct_historical_generators_never_expose_rejected_values(
    generator: str, case_id: str, document: dict[str, Any], secrets: tuple[str, ...]
) -> None:
    entry = rust_domain_gen.generate if generator == "rust" else ts_domain_gen.generate
    expected_error = (
        rust_domain_gen.RustGenError if generator == "rust" else ts_domain_gen.TsGenError
    )
    with pytest.raises(expected_error) as raised:
        entry(document)
    _assert_no_secrets(raised.value, secrets, (generator, case_id))


def test_valid_historical_generator_outputs_remain_byte_identical() -> None:
    document = _minimal_document()
    rust_output = rust_domain_gen.generate(document)
    ts_output = ts_domain_gen.generate(document)
    assert hashlib.sha256(rust_output.encode("utf-8")).hexdigest() == (
        "216655021788e62904ddf3120ab1a7ad91c88ce0217a0ecc18b01e97fa3dd687"
    )
    assert hashlib.sha256(ts_output.encode("utf-8")).hexdigest() == (
        "814594c4cf04470de51eca75c0ed725f25b7ed30c9b1612d72c2717b9455e177"
    )
    assert rust_output == (
        ROOT / "native" / "rust" / "generated" / "replenishment-domain" / "src" / "lib.rs"
    ).read_text(encoding="utf-8")
    assert ts_output == (
        ROOT / "native" / "typescript" / "generated" / "replenishment-domain" / "src" / "index.ts"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "entry_name", ["rust_type_model", "rust_codec_module", "rust_codec_package"]
)
@pytest.mark.parametrize("shape", ["mapping", "text", "bytes"])
def test_direct_rust_enum_member_error_never_exposes_rejected_token(
    entry_name: str, shape: str
) -> None:
    secret = "9SECRET_ENUM_42"
    document = _base_document()
    document["objectTypes"][0]["fields"][5]["type"]["members"][0] = secret
    with pytest.raises(RustTypeModelError) as raised:
        _ENTRY_POINTS[entry_name](_as_source(document, shape))
    error = raised.value
    assert str(error) == "enum member <redacted> cannot become a Rust variant."
    _assert_no_secrets(error, (secret,), (entry_name, shape))


@pytest.mark.parametrize("entry_name", ["rust_type_model", "rust_codec_package"])
def test_direct_rust_enum_collision_hides_raw_and_derived_names(entry_name: str) -> None:
    raw = "SECRET_ENUM_7B2E"
    derived = "SECRETENUM7B2E"
    document = _base_document()
    document["objectTypes"][0]["fields"][5]["type"]["members"] = [raw, derived, "discontinued"]
    with pytest.raises(RustTypeModelError) as raised:
        _ENTRY_POINTS[entry_name](document)
    error = raised.value
    assert str(error) == (
        "enum <redacted> has colliding Rust variants: ['<redacted>', '<redacted>', '<redacted>']."
    )
    _assert_no_secrets(error, (raw, derived), entry_name)
    # TypeScript emits enum string literals without projecting Rust variant identifiers.
    assert generate_ts_type_model(document)


@pytest.mark.parametrize(
    "entry_name,error_type",
    [("rust_codec_module", RustCodecError), ("ts_codec_module", TsCodecError)],
)
def test_direct_codec_scalar_errors_tokenize_rejected_name(
    entry_name: str, error_type: type[RustCodecError] | type[TsCodecError]
) -> None:
    scalar = "bytes"
    document = _base_document()
    document["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": scalar}
    with pytest.raises(error_type) as raised:
        _ENTRY_POINTS[entry_name](document)
    error = raised.value
    assert error.code == "unsupported_scalar"
    assert error.path == "/objectTypes/0/fields/0"
    assert "<redacted>" in str(error) and scalar not in str(error)
    _assert_no_secrets(error, (scalar,), entry_name)


def test_valid_structural_ir_v2_generator_outputs_are_byte_identical() -> None:
    raw = READER_FIXTURE.read_text(encoding="utf-8")
    outputs = {
        "rust_type_model": generate_rust_type_model(raw),
        "ts_type_model": generate_ts_type_model(raw),
        "rust_codec_module": generate_rust_codec_module(raw),
        "ts_codec_module": generate_ts_codec_module(raw),
        "rust_package": generate_rust_codec_package(raw),
        "ts_package": generate_ts_codec_package(raw),
    }
    expected = {
        "rust_type_model": "c4d409018464343e6041ac8898e089125ca80a8d37992fed5e2846782fc7674b",
        "ts_type_model": "27c3d391c898a46d913bf56012fbe538cb93be4b6f296f22f14bd811b64c6579",
        "rust_codec_module": "b1508ae0f270464908e22b8855f3984df8458d1507590ee3a339374336ed5412",
        "ts_codec_module": "196a8e38c279eb8a8f80d16ddd2ad9267667c443d6d50a848bd9cea68d795f45",
        "rust_package": "90b5a6962ff37d9ed107cf9c02cb34906e34fce482a1d82708d4bba95b41dd2a",
        "ts_package": "4a0a4cbed504b4ed4d32e10c0151cec64b16e779d336f9145d110ddb9d692c91",
    }
    for name, output in outputs.items():
        text = json.dumps(output, sort_keys=True) if isinstance(output, dict) else output
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == expected[name], name
