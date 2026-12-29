"""Value-free reader errors from directly callable author generators."""

from __future__ import annotations

import copy
import dataclasses
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from codology.author import generate_api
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
    assert error.__cause__ is None, case_id
    assert all(secret not in text for text in _exposed_text(error)), (entry_name, shape, case_id)
    assert all("SECRET_" not in text for text in _exposed_text(error)), (entry_name, shape, case_id)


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
