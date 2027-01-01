from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from codology import (
    GENERATE_ERROR_CODES,
    GENERATE_STAGES,
    GENERATE_TARGETS,
    GenerateDiagnostic,
    GeneratedPackage,
    GenerateError,
    GenerateOptions,
    GenerationMetadata,
    generate_package,
)
from codology.author import generate_package as author_generate_package
from codology.author.generate_api import (
    GENERATE_API_VERSION,
    contains_absolute_path_text,
    scrub_absolute_path_message,
    starts_with_absolute_root,
)
from codology.author.generate_api import generate_package as api_generate_package
from codology.author.rust_codec_gen import generate_rust_codec_package
from codology.author.rust_type_model_gen import generate_rust_type_model
from codology.author.ts_codec_gen import generate_ts_codec_package
from codology.author.ts_type_model_gen import generate_ts_type_model
from codology.model.structural_ir import IR_FORMAT_V2
from codology.model.structural_ir_export import canonical_structural_ir_bytes
from tests.test_compiler_cli import (
    _generate,
    _populate_workspace,
    _snapshot,
)
from tests.test_rust_codec_gen import (
    CONSUMER_SOURCE as RUST_CONSUMER_SOURCE,
)
from tests.test_rust_codec_gen import (
    _cargo,
    _expected_canonical_wire,
    _run_consumer,
    _scratch,
    _valid_wire,
)
from tests.test_ts_codec_gen import (
    CONSUMER_SOURCE as TS_CONSUMER_SOURCE,
)
from tests.test_ts_codec_gen import (
    _compile,
    _run,
)
from tests.test_ts_codec_gen import (
    _scratch as _ts_scratch,
)

ROOT = Path(__file__).resolve().parents[1]
CODEC_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
READER_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-reader.json"
TS_SCALARS_FIXTURE = ROOT / "tests" / "fixtures" / "structural-ir-v2-ts-scalars.json"
TS_IR_PACKAGE = ROOT / "native" / "typescript" / "ir"
RUST_IR_CRATE = ROOT / "native" / "rust" / "ir"

RUST_FILES = frozenset({"Cargo.toml", "src/lib.rs", "src/types.rs", "src/codec.rs"})
TS_FILES = frozenset({"domain.ts", "codec.ts", "package.json"})

_CROSS_PROCESS_PROBE = """
import hashlib, sys
from pathlib import Path
from codology import generate_package
raw = Path(sys.argv[1]).read_bytes()
for target in ("rust", "typescript"):
    package = generate_package(raw, target=target)
    print(target, hashlib.sha256(package.to_json()).hexdigest(), package.digest)
"""


def _fixture() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(CODEC_FIXTURE.read_text(encoding="utf-8")))


def _diagnostic(error: GenerateError) -> GenerateDiagnostic:
    assert isinstance(error.diagnostic, GenerateDiagnostic)
    assert error.diagnostic.code in GENERATE_ERROR_CODES
    assert error.diagnostic.stage in GENERATE_STAGES
    assert isinstance(error.diagnostic.to_json(), bytes)
    assert json.loads(error.diagnostic.to_json()) == error.diagnostic.to_dict()
    return error.diagnostic


def test_public_boundaries_expose_the_same_generate_operation() -> None:
    assert generate_package is author_generate_package
    assert generate_package is api_generate_package


def test_one_ir_generates_both_complete_packages_with_reproducible_metadata() -> None:
    raw = CODEC_FIXTURE.read_bytes()
    rust = generate_package(raw, target="rust")
    ts = generate_package(raw, target="typescript")
    canonical = canonical_structural_ir_bytes(_fixture())
    digest = rust.metadata.source_ir_sha256
    assert digest == hashlib.sha256(canonical).hexdigest()

    assert isinstance(rust, GeneratedPackage)
    assert isinstance(ts, GeneratedPackage)
    assert isinstance(rust.metadata, GenerationMetadata)
    assert frozenset({"rust", "typescript", "json-schema"}) == GENERATE_TARGETS
    assert frozenset(rust.files) == RUST_FILES
    assert frozenset(ts.files) == TS_FILES
    assert rust.metadata.target == "rust"
    assert ts.metadata.target == "typescript"
    assert rust.files["src/types.rs"] == generate_rust_type_model(raw).encode("utf-8")
    assert ts.files["domain.ts"] == generate_ts_type_model(raw).encode("utf-8")
    assert rust.files["src/codec.rs"] == generate_rust_codec_package(raw)["src/codec.rs"].encode(
        "utf-8"
    )
    assert ts.files["codec.ts"] == generate_ts_codec_package(raw)["codec.ts"].encode("utf-8")

    for package in (rust, ts):
        meta = package.metadata
        assert meta.api_version == GENERATE_API_VERSION
        assert meta.generator_version == GENERATE_API_VERSION
        assert set(meta.backend_versions) == {
            "json_schema_gen",
            "rust_type_model_gen",
            "rust_codec_gen",
            "ts_type_model_gen",
            "ts_codec_gen",
        }
        assert meta.ir_format == IR_FORMAT_V2
        assert meta.descriptor_format == "codology.ir.descriptor/2"
        assert meta.source_ir_identity == f"{IR_FORMAT_V2}@sha256:{digest}"
        assert len(digest) == 64
        assert meta.options == GenerateOptions().to_dict()
        assert meta.options_fingerprint == GenerateOptions().fingerprint()
        assert package.to_json() == generate_package(raw, target=package.target).to_json()
        assert json.loads(package.to_json()) == package.to_dict()
        assert (
            package.digest
            == hashlib.sha256(
                json.dumps(
                    [
                        [name, hashlib.sha256(content).hexdigest()]
                        for name, content in package.files.items()
                    ],
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("ascii")
            ).hexdigest()
        )
        assert str(ROOT) not in package.to_json().decode("utf-8")

    assert rust.metadata.source_ir_sha256 == ts.metadata.source_ir_sha256
    assert rust.metadata.options_fingerprint == ts.metadata.options_fingerprint
    assert rust.digest != ts.digest


def test_canonical_mapping_and_options_are_reproducible_and_order_independent() -> None:
    raw = CODEC_FIXTURE.read_bytes()
    document = _fixture()
    reversed_document = dict(reversed(list(document.items())))
    expected = generate_package(raw, target="typescript")

    as_mapping = generate_package(reversed_document, target="typescript")
    as_text = generate_package(raw.decode("utf-8"), target="typescript")
    assert as_mapping.to_json() == expected.to_json()
    assert as_text.to_json() == expected.to_json()
    assert (
        generate_package(raw, target="typescript", options=GenerateOptions()).to_json()
        == expected.to_json()
    )
    assert generate_package(raw, target="typescript", options={}).to_json() == expected.to_json()

    with_source = generate_package(
        raw,
        target="typescript",
        options=GenerateOptions(include_source_ir=True, package_label="catalog-v2"),
    )
    assert with_source.files["source-ir.json"] == json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert {
        name: content for name, content in with_source.files.items() if name != "source-ir.json"
    } == dict(expected.files)
    assert with_source.metadata.options == {
        "rust_ir_dependency_path": "../../ir",
        "include_source_ir": True,
        "package_label": "catalog-v2",
        "definition": None,
    }
    assert with_source.metadata.options_fingerprint != expected.metadata.options_fingerprint
    assert (
        with_source.to_json()
        == generate_package(
            raw,
            target="typescript",
            options={"include_source_ir": True, "package_label": "catalog-v2"},
        ).to_json()
    )

    rust_custom = generate_package(
        raw,
        target="rust",
        options={"rust_ir_dependency_path": "../native/rust/ir"},
    )
    assert (
        rust_custom.to_json()
        == generate_package(
            raw,
            target="rust",
            options=GenerateOptions(rust_ir_dependency_path="../native/rust/ir"),
        ).to_json()
    )
    assert 'path = "../native/rust/ir"' in rust_custom.files["Cargo.toml"].decode("utf-8")
    assert (
        rust_custom.files["src/types.rs"]
        == generate_package(raw, target="rust").files["src/types.rs"]
    )


def test_double_generation_is_byte_identical_across_processes_and_hash_seeds() -> None:
    outputs: list[str] = []
    for seed in ("1", "7"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        result = subprocess.run(
            [sys.executable, "-c", _CROSS_PROCESS_PROBE, str(CODEC_FIXTURE)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        outputs.append(result.stdout)
    assert outputs[0] == outputs[1]
    assert len(outputs[0].splitlines()) == 2
    for line in outputs[0].splitlines():
        target, payload_hash, package_digest = line.split()
        package = generate_package(CODEC_FIXTURE.read_bytes(), target=target)
        assert payload_hash == hashlib.sha256(package.to_json()).hexdigest()
        assert package_digest == package.digest


def test_wrong_ir_version_and_bad_target_have_distinct_structured_diagnostics() -> None:
    document = _fixture()
    version_codes: set[str] = set()
    for bad_version in ("codology.ir.minimal/1", "codology.ir.minimal/3", 3, None):
        broken = {**document, "irFormat": bad_version}
        with pytest.raises(GenerateError) as raised:
            generate_package(broken, target="rust")
        diagnostic = _diagnostic(raised.value)
        assert diagnostic.code == "unsupported_ir_version"
        assert diagnostic.path == "/irFormat"
        assert diagnostic.stage == "ir"
        assert diagnostic.details["expected"] == IR_FORMAT_V2
        version_codes.add(diagnostic.code)

    bad_targets: tuple[tuple[object, str], ...] = (
        ("go", "str"),
        ("", "str"),
        ("Rust", "str"),
        (None, "NoneType"),
        (42, "int"),
        ("/private/workspace/.tmp/secret-ir", "absolute-path-string"),
        ("F:/private/workspace/.tmp/secret-ir", "absolute-path-string"),
        ("C:\\private\\workspace\\.tmp\\secret-ir", "absolute-path-string"),
        ("\\\\server\\share\\secret-ir", "absolute-path-string"),
    )
    for bad_target, expected_actual in bad_targets:
        with pytest.raises(GenerateError) as raised:
            generate_package(document, target=cast(str, bad_target))
        diagnostic = _diagnostic(raised.value)
        assert diagnostic.code == "unsupported_target"
        assert diagnostic.path == "target"
        assert diagnostic.stage == "input"
        assert diagnostic.details["expected"] == ["json-schema", "rust", "typescript"]
        assert diagnostic.details["actual"] == expected_actual
        if isinstance(bad_target, str) and bad_target:
            assert bad_target not in diagnostic.to_json().decode("utf-8")

    assert version_codes == {"unsupported_ir_version"}
    assert "unsupported_ir_version" != "unsupported_target"


_INVALID_OPTION_VECTORS: tuple[tuple[str, str, object, str, str], ...] = (
    ("include_source_ir_int", "include_source_ir", 1, "options.include_source_ir", "int"),
    ("include_source_ir_str", "include_source_ir", "true", "options.include_source_ir", "str"),
    (
        "dependency_absolute",
        "rust_ir_dependency_path",
        "/absolute/ir",
        "options.rust_ir_dependency_path",
        "absolute-path-string",
    ),
    (
        "dependency_windows",
        "rust_ir_dependency_path",
        "C:\\ir",
        "options.rust_ir_dependency_path",
        "absolute-path-string",
    ),
    (
        "dependency_empty",
        "rust_ir_dependency_path",
        "",
        "options.rust_ir_dependency_path",
        "str",
    ),
    ("label_spaces", "package_label", "bad label", "options.package_label", "str"),
    ("label_int", "package_label", 42, "options.package_label", "int"),
)


def test_unknown_option_and_wrong_options_type_are_structured() -> None:
    raw = CODEC_FIXTURE.read_bytes()
    with pytest.raises(GenerateError) as raised:
        generate_package(
            raw, target="rust", options={"include_source_ir": True, "nope": 1, "bogus": 2}
        )
    unknown = _diagnostic(raised.value)
    assert unknown.code == "unknown_option"
    assert unknown.path == "/options"
    assert unknown.stage == "options"
    assert unknown.details["unknown_options"] == ["redacted-option", "redacted-option"]

    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target="typescript", options=cast(Any, []))
    diagnostic = _diagnostic(raised.value)
    assert diagnostic.code == "invalid_option"
    assert diagnostic.path == "options"
    assert diagnostic.stage == "options"


def test_path_shaped_unknown_option_keys_use_value_free_token() -> None:
    raw = CODEC_FIXTURE.read_bytes()
    for key in (
        "F:/private/workspace/.tmp/secret-ir",
        "C:\\private\\workspace\\.tmp\\secret-ir",
        "/private/workspace/.tmp/secret-ir",
        "\\\\server\\share\\secret-ir",
        "prefix/F:/private/workspace/.tmp/secret-ir",
        "/秘密/文書",
        "/秘密/private/doc",
        "F:/秘密/文書",
    ):
        with pytest.raises(GenerateError) as raised:
            generate_package(raw, target="rust", options={key: 1})
        diagnostic = _diagnostic(raised.value)
        assert diagnostic.code == "unknown_option"
        assert diagnostic.path == "/options"
        assert diagnostic.stage == "options"
        assert diagnostic.message == "unknown generate option: redacted-option"
        assert diagnostic.details["unknown_options"] == ["redacted-option"]
        assert key not in diagnostic.to_json().decode("utf-8")


def test_relative_and_ordinary_keys_are_not_treated_as_absolute_paths() -> None:
    for value in (
        "../../ir",
        "./秘密/文書",
        "foo/bar",
        "nope",
        "bad label",
        "bogus",
        "words / more",
    ):
        assert not contains_absolute_path_text(value)


def test_detector_handles_space_leading_and_embedded_paths() -> None:
    for value in (
        "/ private",
        "/ private/customer",
        "/ private/customer/orders",
        "--unknown=/ private/customer",
        "--unknown// private/customer",
        "../../notes;/private/customer",
        "../../notes;/ private/customer",
        "../../notes;/秘密/文書",
    ):
        assert contains_absolute_path_text(value)


def test_root_boundary_accepts_punctuation_leading_segments() -> None:
    raw = CODEC_FIXTURE.read_bytes()
    paths = (
        "/=private",
        "/-private",
        "/_private",
        "/.private",
        "/+private",
        "/@private",
        "/%private",
        "/(private",
        "/~private",
    )
    for path in paths:
        assert starts_with_absolute_root(path)
        assert contains_absolute_path_text(path)
        for target, options in (
            ("rust", {"rust_ir_dependency_path": path}),
            ("rust", {path: 1}),
            (path, None),
        ):
            with pytest.raises(GenerateError) as raised:
                generate_package(raw, target=target, options=options)
            assert path not in raised.value.diagnostic.to_json().decode("utf-8")
    assert not starts_with_absolute_root("words")
    assert not contains_absolute_path_text("words / more")


def test_message_scrub_covers_separate_path_tokens_and_keeps_prose() -> None:
    for message, marker in (
        ("unrecognized arguments: --bogus /private/customer", "/private/customer"),
        ("unrecognized arguments: --bogus / private/customer", "/ private/customer"),
        ("unrecognized arguments: --bogus / 秘密/文書", "/ 秘密/文書"),
        ("unrecognized arguments: --bogus F:/abs/path", "F:/abs/path"),
        ("unrecognized arguments: --bogus /秘密/文書", "/秘密/文書"),
        (
            "unrecognized arguments: --bogus ../../notes;/private/customer",
            "../../notes;/private/customer",
        ),
        ("unrecognized arguments: --unknown=/ private/customer", "/ private/customer"),
    ):
        assert marker not in scrub_absolute_path_message(message)
    for prose in (
        "invalid choice: 'words / more'",
        "unrecognized arguments: words / more and / stuff",
        "the following arguments are required: --target",
    ):
        assert scrub_absolute_path_message(prose) == prose


@pytest.mark.parametrize(
    ("name", "field", "value", "expected_path", "expected_actual"),
    _INVALID_OPTION_VECTORS,
    ids=[item[0] for item in _INVALID_OPTION_VECTORS],
)
def test_invalid_options_rejected_identically_across_all_input_forms(
    name: str, field: str, value: object, expected_path: str, expected_actual: str
) -> None:
    del name
    raw = CODEC_FIXTURE.read_bytes()
    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target="rust", options={field: value})
    reference = _diagnostic(raised.value)
    assert reference.code == "invalid_option"
    assert reference.path == expected_path
    assert reference.stage == "options"
    assert reference.details["actual"] == expected_actual
    encoded = json.dumps(reference.to_dict())
    if isinstance(value, str) and value:
        assert value not in encoded

    with pytest.raises(GenerateError) as raised:
        GenerateOptions(**cast(dict[str, Any], {field: value}))
    assert _diagnostic(raised.value).to_dict() == reference.to_dict()

    mutated = GenerateOptions()
    object.__setattr__(mutated, field, value)
    for target in ("rust", "typescript"):
        with pytest.raises(GenerateError) as raised:
            generate_package(raw, target=target, options=mutated)
        assert _diagnostic(raised.value).to_dict() == reference.to_dict()


def test_invalid_ir_passthrough_and_backend_failure_are_distinct_with_no_package() -> None:
    document = _fixture()
    bad_json = b"{"
    bad_utf8 = b"\xff\xfe"
    broken_field = copy.deepcopy(document)
    broken_field["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": "strange"}
    bad_descriptor = {**document, "descriptorFormat": "codology.ir.descriptor/9"}

    for bad_ir, expected_path, expected_code in (
        (bad_json, "", "invalid_json"),
        (bad_utf8, "", "invalid_json"),
        (broken_field, "/objectTypes/0/fields/0/type/name", "unsupported_fact"),
        (bad_descriptor, "/descriptorFormat", "unsupported_descriptor_format"),
        (42, "", "invalid_input_type"),
    ):
        with pytest.raises(GenerateError) as raised:
            generate_package(cast(Any, bad_ir), target="rust")
        diagnostic = _diagnostic(raised.value)
        assert diagnostic.code == "invalid_ir"
        assert diagnostic.path == expected_path
        assert diagnostic.stage == "ir"
        assert diagnostic.details["reader_code"] == expected_code

    scalars = TS_SCALARS_FIXTURE.read_bytes()
    for target, backend_type in (("rust", "RustCodecError"), ("typescript", "TsCodecError")):
        with pytest.raises(GenerateError) as raised:
            generate_package(scalars, target=target)
        diagnostic = _diagnostic(raised.value)
        assert diagnostic.code == "generation_failed"
        assert diagnostic.stage == "generation"
        assert diagnostic.details["backend"] == target
        assert diagnostic.details["backend_error_type"] == backend_type
        assert diagnostic.details["backend_code"] == "unsupported_scalar"
        assert diagnostic.message == f"{target} package generation failed: unsupported_scalar"
        assert "bytes" not in diagnostic.message

    codes = {
        "unsupported_ir_version",
        "unsupported_target",
        "unknown_option",
        "invalid_option",
        "invalid_ir",
        "generation_failed",
    }
    assert codes == GENERATE_ERROR_CODES


def test_rust_package_from_api_compiles_and_consumer_computes() -> None:
    root = _scratch("generate-api-rust-")
    try:
        ir_path = os.path.relpath(RUST_IR_CRATE.resolve(), root.resolve()).replace("\\", "/")
        package = generate_package(
            CODEC_FIXTURE.read_bytes(),
            target="rust",
            options=GenerateOptions(rust_ir_dependency_path=ir_path),
        )
        for name, content in package.files.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        bin_dir = root / "src" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        (bin_dir / "consumer.rs").write_text(RUST_CONSUMER_SOURCE, encoding="utf-8")

        compiled = _cargo(root, "build", "--quiet", "--bin", "consumer")
        assert compiled.returncode == 0, compiled.stderr
        cases = root / "cases"
        cases.mkdir()
        (cases / "wire.json").write_text(json.dumps(_valid_wire()), encoding="utf-8")
        (cases / "expected.json").write_text(
            json.dumps(_expected_canonical_wire()), encoding="utf-8"
        )
        run = _run_consumer(
            root, "valid", str(cases / "wire.json"), str(cases / "expected.json"), build=False
        )
        assert run.returncode == 0, run.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 COMPUTE_CALLS=10"
            in run.stdout
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_typescript_package_from_api_typechecks_and_consumer_computes() -> None:
    root = _ts_scratch("generate-api-ts-")
    try:
        package = generate_package(CODEC_FIXTURE.read_bytes(), target="typescript")
        for name, content in package.files.items():
            (root / name).write_bytes(content)
        modules = root / "node_modules" / "@codology"
        modules.mkdir(parents=True, exist_ok=True)
        (modules / "minimal-ir").symlink_to(TS_IR_PACKAGE.resolve(), target_is_directory=True)
        (root / "consumer.ts").write_text(TS_CONSUMER_SOURCE, encoding="utf-8")

        compiled = _compile(root, ("domain.ts", "codec.ts", "consumer.ts"))
        assert compiled.returncode == 0, compiled.stderr
        (root / "wire.json").write_text(json.dumps(_valid_wire()), encoding="utf-8")
        (root / "canonical.json").write_text(
            json.dumps(_expected_canonical_wire()), encoding="utf-8"
        )
        run = _run(root, "valid", "wire.json", "canonical.json")
        assert run.returncode == 0, run.stderr
        assert (
            "AVAILABLE=9007199254740980.50 MONEY_TOTAL=112589990684262256.2500 COMPUTE_CALLS=10"
            in run.stdout
        )
        assert "PRESENCE_OK" in run.stdout
    finally:
        shutil.rmtree(root, ignore_errors=True)


_SECRET_EXPECTED = "SECRET_EXPECTED_9F3A"


def _reader_expected_cases() -> list[tuple[str, dict[str, Any], str, str, str, str]]:
    """Cases with caller-controlled or fixed reader expectations, in string/tuple shapes."""
    base = json.loads(READER_FIXTURE.read_text(encoding="utf-8"))
    cases: list[tuple[str, dict[str, Any], str, str, str, str]] = []

    duplicate_module_prior = copy.deepcopy(base)
    duplicate_module_prior["modules"][0]["version"] = _SECRET_EXPECTED
    later_module = copy.deepcopy(duplicate_module_prior["modules"][0])
    later_module["version"] = "1.0.0"
    duplicate_module_prior["modules"].append(later_module)
    cases.append(
        (
            "duplicate_module_secret_prior_version",
            duplicate_module_prior,
            "/modules/2/identity",
            "duplicate_identity",
            "str",
            "str",
        )
    )

    duplicate_module_actual = copy.deepcopy(base)
    later_module = copy.deepcopy(duplicate_module_actual["modules"][0])
    later_module["version"] = _SECRET_EXPECTED
    duplicate_module_actual["modules"].append(later_module)
    cases.append(
        (
            "duplicate_module_secret_actual_version",
            duplicate_module_actual,
            "/modules/2/identity",
            "duplicate_identity",
            "str",
            "str",
        )
    )

    duplicate_definition = copy.deepcopy(base)
    duplicate_definition["objectTypes"][0]["version"] = _SECRET_EXPECTED
    later_definition = copy.deepcopy(duplicate_definition["objectTypes"][0])
    later_definition["version"] = "1.0.0"
    duplicate_definition["objectTypes"].append(later_definition)
    cases.append(
        (
            "duplicate_definition_secret_prior_version",
            duplicate_definition,
            "/objectTypes/5/identity",
            "duplicate_identity",
            "str",
            "str",
        )
    )

    missing_interface_field = copy.deepcopy(base)
    missing_interface_field["interfaces"][0]["fields"][0]["name"] = _SECRET_EXPECTED
    missing_interface_field["objectTypes"][3]["fields"][0]["name"] = "renamed_field"
    cases.append(
        (
            "missing_interface_field_secret_name",
            missing_interface_field,
            "/objectTypes/3/fields",
            "invalid_document",
            "str",
            "str",
        )
    )

    composition_contract = copy.deepcopy(base)
    contract = copy.deepcopy(composition_contract["interfaces"][0])
    contract["identity"] = f"inventory.{_SECRET_EXPECTED}"
    contract["version"] = _SECRET_EXPECTED
    composition_contract["interfaces"].append(contract)
    composition_contract["compositions"][0]["contract"] = {
        "identity": contract["identity"],
        "version": contract["version"],
    }
    cases.append(
        (
            "composition_contract_secret_identity_version",
            composition_contract,
            "/compositions/0/members/0/version",
            "invalid_document",
            "str",
            "tuple",
        )
    )

    interface_facts = copy.deepcopy(base)
    interface_facts["interfaces"][0]["fields"][0]["unit"] = _SECRET_EXPECTED
    cases.append(
        (
            "interface_field_facts_secret_unit_tuple",
            interface_facts,
            "/objectTypes/3/fields/0",
            "invalid_document",
            "tuple",
            "tuple",
        )
    )

    unknown_property = copy.deepcopy(base)
    unknown_property["modules"][0]["bogus_property"] = "caller-value"
    cases.append(
        (
            "unknown_property_fixed_expected_tuple",
            unknown_property,
            "/modules/0/bogus_property",
            "invalid_document",
            "tuple",
            "str",
        )
    )

    non_text_identity = copy.deepcopy(base)
    non_text_identity["modules"][0]["identity"] = 123
    cases.append(
        (
            "non_text_identity_fixed_expected_string",
            non_text_identity,
            "/modules/0/identity",
            "invalid_document",
            "str",
            "str",
        )
    )
    return cases


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_reader_expected_values_never_reach_diagnostic_details(tmp_path: Path, target: str) -> None:
    workspace = tmp_path / "workspace"
    sentinels = _populate_workspace(workspace)
    ir_path = tmp_path / "broken.json"
    secret = _SECRET_EXPECTED.encode("utf-8")

    for (
        case_id,
        document,
        expected_path,
        reader_code,
        expected_token,
        actual_token,
    ) in _reader_expected_cases():
        raw = json.dumps(document).encode("utf-8")
        with pytest.raises(GenerateError) as raised:
            generate_package(raw, target=target)
        diagnostic = raised.value.diagnostic
        assert diagnostic.code == "invalid_ir", case_id
        assert diagnostic.path == expected_path, case_id
        assert diagnostic.details["reader_code"] == reader_code, case_id
        assert diagnostic.details["expected"] == expected_token, case_id
        assert diagnostic.details["actual"] == actual_token, case_id
        assert secret not in diagnostic.to_json(), case_id

        ir_path.write_bytes(raw)
        machine = _generate(ir_path, target, workspace)
        assert machine.returncode == 1, case_id
        assert machine.stderr == b"", case_id
        decoded = json.loads(machine.stdout)
        assert decoded["code"] == "invalid_ir", case_id
        assert decoded["path"] == expected_path, case_id
        assert decoded["details"]["reader_code"] == reader_code, case_id
        assert decoded["details"]["expected"] == expected_token, case_id
        assert secret not in machine.stdout, case_id

        human = _generate(ir_path, target, workspace, json_mode=False)
        assert human.returncode == 1, case_id
        assert human.stdout == b"", case_id
        assert b"invalid_ir" in human.stderr, case_id
        assert expected_path.encode("utf-8") in human.stderr, case_id
        assert secret not in human.stderr, case_id
        assert _snapshot(workspace) == sentinels


@pytest.mark.parametrize("target", ["rust", "typescript"])
def test_unsupported_ir_version_expected_remains_fixed_constant(
    tmp_path: Path, target: str
) -> None:
    document = json.loads(READER_FIXTURE.read_text(encoding="utf-8"))
    document["irFormat"] = _SECRET_EXPECTED
    raw = json.dumps(document).encode("utf-8")
    with pytest.raises(GenerateError) as raised:
        generate_package(raw, target=target)
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "unsupported_ir_version"
    assert diagnostic.path == "/irFormat"
    assert diagnostic.details == {
        "reader_code": "unsupported_ir_format",
        "expected": IR_FORMAT_V2,
        "actual": "str",
    }
    assert _SECRET_EXPECTED.encode("utf-8") not in diagnostic.to_json()

    workspace = tmp_path / "workspace"
    _populate_workspace(workspace)
    ir_path = tmp_path / "broken.json"
    ir_path.write_bytes(raw)
    machine = _generate(ir_path, target, workspace)
    assert machine.returncode == 1
    assert _SECRET_EXPECTED.encode("utf-8") not in machine.stdout
    assert json.loads(machine.stdout)["details"]["expected"] == IR_FORMAT_V2
