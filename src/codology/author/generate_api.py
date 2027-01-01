"""Public generate operation over checked structural IR for domain packages.

One checked structural IR `/2` document is validated once, canonically encoded,
and projected through the Rust or TypeScript domain generator pair. The return
value is an in-memory package of deterministic UTF-8 bytes with generation
metadata; failures raise :class:`GenerateError` with a structured diagnostic
and never emit a partial-looking package.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import Final, Literal, cast

from codology.author import (
    json_schema_gen,
    rust_codec_gen,
    rust_type_model_gen,
    ts_codec_gen,
    ts_type_model_gen,
)
from codology.model.ir import IrNonCanonicalValue
from codology.model.structural_ir import (
    IR_FORMAT_V2,
    StructuralIrError,
    read_structural_ir,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

GENERATE_API_VERSION: Final = "0.1.0"
GENERATE_TARGETS: Final[frozenset[str]] = frozenset({"rust", "typescript", "json-schema"})
GenerateTarget = Literal["rust", "typescript", "json-schema"]

GENERATE_STAGES: Final[frozenset[str]] = frozenset({"input", "options", "ir", "generation"})
GENERATE_ERROR_CODES: Final[frozenset[str]] = frozenset(
    {
        "unsupported_ir_version",
        "unsupported_target",
        "unknown_option",
        "invalid_option",
        "invalid_ir",
        "generation_failed",
    }
)

_BACKEND_VERSIONS: Final[Mapping[str, str]] = {
    "json_schema_gen": json_schema_gen.GENERATOR_VERSION,
    "rust_type_model_gen": rust_type_model_gen.GENERATOR_VERSION,
    "rust_codec_gen": rust_codec_gen.GENERATOR_VERSION,
    "ts_type_model_gen": ts_type_model_gen.GENERATOR_VERSION,
    "ts_codec_gen": ts_codec_gen.GENERATOR_VERSION,
}
_DEPENDENCY_PATH: Final = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$")
_LABEL: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DEFINITION: Final = re.compile(r"^\S.*@\S.*$")
_BACKEND_CODE: Final = re.compile(r"^[a-z][a-z0-9_]*$")
_UNRECOGNIZED_OPTION_TOKEN: Final = "redacted-option"
_READER_SOURCE: Final = "codology.model.structural_ir.StructuralIrError"

_ABSOLUTE_PATH_SEGMENT: Final = r"[ \t]*[^\s\\/'\"=:;,][^\\/'\"=:;,]*"
_EMBEDDED_PATH_SEGMENT: Final = r"[ \t]*[^\s\\/'\";,:][^\\/'\"=:;,]*"
_ABSOLUTE_DRIVE_OR_UNC: Final = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)")
_ABSOLUTE_SLASH: Final = re.compile(rf"(?:^|[^A-Za-z0-9_.\s-])([\\/]){_ABSOLUTE_PATH_SEGMENT}")
_EMBEDDED_SLASH: Final = re.compile(rf"[\\/='\";,:]([\\/]){_EMBEDDED_PATH_SEGMENT}")
_RELATIVE_PREFIX: Final = re.compile(r"(?:\.\.?/)+")
_MULTI_TOKEN_PATH: Final = re.compile(
    r"(?<=\s)([\\/])[ \t]+[^\s\\/'\"=:;,]+(?:[\\/][^\s\\/'\"=:;,]+)+"
)


def starts_with_absolute_root(value: str) -> bool:
    """Recognise '/'/'\\'/drive/UNC roots regardless of the following character."""
    return (value.startswith(("/", "\\")) and len(value) > 1) or (
        _ABSOLUTE_DRIVE_OR_UNC.match(value) is not None
    )


def contains_absolute_path_text(value: str) -> bool:
    """Recognise absolute POSIX/drive/UNC paths, including Unicode and space-leading segments."""
    return _absolute_path_start(value) is not None


def _absolute_path_start(value: str) -> int | None:
    if starts_with_absolute_root(value):
        return 0
    relative = _RELATIVE_PREFIX.match(value)
    candidates: list[int] = []
    drive = _ABSOLUTE_DRIVE_OR_UNC.search(value)
    if drive is not None:
        candidates.append(drive.start())
    slash = (
        _EMBEDDED_SLASH.search(value, relative.end() - 1)
        if relative is not None
        else _ABSOLUTE_SLASH.search(value)
    )
    if slash is not None:
        candidates.append(slash.start(1))
    if not candidates:
        return None
    start = min(candidates)
    while start < len(value) and value[start] in "\\/='\";:,":
        start += 1
    return start


def scrub_absolute_path_text(value: str) -> str:
    """Replace an absolute path span in free text with a value-free token."""
    start = _absolute_path_start(value)
    return value if start is None else value[:start] + "absolute-path-string"


def scrub_absolute_path_message(message: str) -> str:
    """Scrub multi-token paths, path spans and whitespace-delimited path tokens."""
    multi_token = _MULTI_TOKEN_PATH.sub("absolute-path-string", message)
    spans_scrubbed = scrub_absolute_path_text(multi_token)
    return " ".join(
        "absolute-path-string" if contains_absolute_path_text(token) else token
        for token in spans_scrubbed.split(" ")
    )


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


def _jsonable(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in cast(list[object], value)]
    if isinstance(value, Mapping):
        return {
            str(key): _jsonable(item) for key, item in cast(Mapping[str, object], value).items()
        }
    return repr(value)


def _empty_details() -> dict[str, object]:
    return {}


@dataclass(frozen=True, slots=True)
class GenerateDiagnostic:
    """One structured failure from the generate operation."""

    code: str
    message: str
    path: str | None = None
    stage: str = "input"
    source: str | None = None
    details: Mapping[str, object] = field(default_factory=_empty_details)

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "stage": self.stage,
            "source": self.source,
            "details": cast(dict[str, object], _jsonable(self.details)),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


class GenerateError(Exception):
    """A generate failure carrying its machine-readable diagnostic."""

    def __init__(self, diagnostic: GenerateDiagnostic) -> None:
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic

    def __str__(self) -> str:
        location = f" at {self.diagnostic.path!r}" if self.diagnostic.path is not None else ""
        return f"{self.diagnostic.code}{location}: {self.diagnostic.message}"


@dataclass(frozen=True, slots=True)
class GenerateOptions:
    """Closed, validated generation options shared by all targets.

    ``rust_ir_dependency_path`` sets the relative ``codology-ir`` path in the
    Rust ``Cargo.toml``; ``include_source_ir`` adds the canonical checked IR to
    the file set; ``package_label`` is a stable metadata label that never
    changes generated code; ``definition`` selects the exact ``identity@version``
    payload definition for the ``json-schema`` target.
    """

    rust_ir_dependency_path: str = "../../ir"
    include_source_ir: bool = False
    package_label: str | None = None
    definition: str | None = None

    def __post_init__(self) -> None:
        _validate_option_values(self.to_dict())

    @classmethod
    def from_mapping(cls, mapping: Mapping[str, object]) -> GenerateOptions:
        """Validate a machine-supplied option mapping or raise ``GenerateError``."""
        known = frozenset(item.name for item in fields(cls))
        unknown = sorted(_UNRECOGNIZED_OPTION_TOKEN for key in mapping if key not in known)
        if unknown:
            raise GenerateError(
                GenerateDiagnostic(
                    code="unknown_option",
                    message=f"unknown generate option: {unknown[0]}",
                    path="/options",
                    stage="options",
                    details={"unknown_options": unknown},
                )
            )
        values: dict[str, object] = {item.name: item.default for item in fields(cls)}
        for key, value in mapping.items():
            values[str(key)] = value
        _validate_option_values(values)
        return cls(
            rust_ir_dependency_path=cast(str, values["rust_ir_dependency_path"]),
            include_source_ir=cast(bool, values["include_source_ir"]),
            package_label=cast(str | None, values["package_label"]),
            definition=cast(str | None, values["definition"]),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "rust_ir_dependency_path": self.rust_ir_dependency_path,
            "include_source_ir": self.include_source_ir,
            "package_label": self.package_label,
            "definition": self.definition,
        }

    def fingerprint(self) -> str:
        return hashlib.sha256(_canonical_json(self.to_dict())).hexdigest()


def _validate_option_values(values: Mapping[str, object]) -> None:
    _check_dependency_path(values["rust_ir_dependency_path"])
    _check_bool(values["include_source_ir"], "include_source_ir")
    _check_label(values["package_label"])
    _check_definition(values["definition"])


def _option_actual_token(value: object) -> str:
    """Value-free diagnostic token: type, plus absoluteness for path-like strings."""
    if isinstance(value, str) and contains_absolute_path_text(value):
        return "absolute-path-string"
    return type(value).__name__


def _option_error(name: str, message: str, expected: str, actual: object) -> GenerateError:
    return GenerateError(
        GenerateDiagnostic(
            code="invalid_option",
            message=message,
            path=f"options.{name}",
            stage="options",
            details={"expected": expected, "actual": _option_actual_token(actual)},
        )
    )


def _check_dependency_path(value: object) -> None:
    if (
        not isinstance(value, str)
        or not _DEPENDENCY_PATH.fullmatch(value)
        or any(segment == "." for segment in value.split("/"))
    ):
        raise _option_error(
            "rust_ir_dependency_path",
            "rust_ir_dependency_path must be a relative POSIX path of safe segments",
            "relative POSIX path",
            value,
        )


def _check_bool(value: object, name: str) -> None:
    if type(value) is not bool:
        raise _option_error(name, f"{name} must be a boolean", "bool", value)


def _check_label(value: object) -> None:
    if value is not None and (not isinstance(value, str) or not _LABEL.fullmatch(value)):
        raise _option_error(
            "package_label",
            "package_label must be a short alphanumeric label or None",
            "label of 1..64 ASCII letters/digits/._- or None",
            value,
        )


def _check_definition(value: object) -> None:
    if value is not None and (not isinstance(value, str) or not _DEFINITION.fullmatch(value)):
        raise _option_error(
            "definition",
            "definition must be formatted as identity@version or None",
            "identity@version or None",
            value,
        )


@dataclass(frozen=True, slots=True)
class GenerationMetadata:
    """Reproducible identity and toolchain facts for one generated package."""

    api_version: str
    generator_version: str
    backend_versions: Mapping[str, str]
    target: GenerateTarget
    ir_format: str
    descriptor_format: str
    source_ir_identity: str
    source_ir_sha256: str
    options: Mapping[str, object]
    options_fingerprint: str

    def to_dict(self) -> dict[str, object]:
        return {
            "api_version": self.api_version,
            "generator_version": self.generator_version,
            "backend_versions": dict(self.backend_versions),
            "target": self.target,
            "ir_format": self.ir_format,
            "descriptor_format": self.descriptor_format,
            "source_ir_identity": self.source_ir_identity,
            "source_ir_sha256": self.source_ir_sha256,
            "options": dict(self.options),
            "options_fingerprint": self.options_fingerprint,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


@dataclass(frozen=True, slots=True)
class GeneratedPackage:
    """A complete in-memory package with deterministic file bytes and metadata."""

    target: GenerateTarget
    files: Mapping[str, bytes]
    metadata: GenerationMetadata

    @property
    def digest(self) -> str:
        entries = [
            [path, hashlib.sha256(content).hexdigest()] for path, content in self.files.items()
        ]
        return hashlib.sha256(_canonical_json(entries)).hexdigest()

    def to_dict(self) -> dict[str, object]:
        return {
            "target": self.target,
            "package_digest": self.digest,
            "metadata": self.metadata.to_dict(),
            "files": [
                {
                    "path": path,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "text": content.decode("utf-8"),
                }
                for path, content in self.files.items()
            ],
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


def _ir_diagnostic(
    code: str,
    message: str,
    *,
    path: str = "",
    details: Mapping[str, object] | None = None,
) -> GenerateError:
    return GenerateError(
        GenerateDiagnostic(
            code=code,
            message=message,
            path=path,
            stage="ir",
            source=_READER_SOURCE,
            details=dict(details or {}),
        )
    )


def _reader_expected_token(value: object) -> str:
    """Value-free diagnostic token for a reader expectation; never emit reader values."""
    return type(value).__name__


def _reader_details(error: StructuralIrError) -> dict[str, object]:
    details: dict[str, object] = {"reader_code": error.code}
    if error.expected is not None:
        details["expected"] = _reader_expected_token(error.expected)
    if error.actual is not None:
        details["actual"] = _option_actual_token(error.actual)
    return details


def _classify_reader_error(error: StructuralIrError) -> GenerateError:
    if error.code == "unsupported_ir_format" or (
        error.path == "/irFormat" and error.code == "invalid_document"
    ):
        return _ir_diagnostic(
            "unsupported_ir_version",
            f"unsupported checked IR version; only {IR_FORMAT_V2!r} is accepted",
            path=error.path,
            details={
                "reader_code": error.code,
                "expected": IR_FORMAT_V2,
                "actual": _option_actual_token(error.actual),
            },
        )
    return _ir_diagnostic(
        "invalid_ir",
        f"checked IR rejected by reader code {error.code}",
        path=error.path,
        details=_reader_details(error),
    )


def _checked_source(source: bytes | str | Mapping[str, object]) -> tuple[dict[str, object], bytes]:
    raw_json = ""
    decode_failure: GenerateError | None = None
    if isinstance(source, bytes):
        try:
            raw_json = source.decode("utf-8")
        except UnicodeDecodeError:
            decode_failure = _ir_diagnostic(
                "invalid_ir",
                "checked IR bytes must be valid UTF-8.",
                details={"reader_code": "invalid_json"},
            )
    elif isinstance(source, str):
        raw_json = source
    elif isinstance(cast(object, source), Mapping):
        try:
            raw_json = json.dumps(source, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            decode_failure = _ir_diagnostic(
                "invalid_ir",
                "checked IR object has no valid JSON encoding.",
                details={"reader_code": "invalid_json"},
            )
    else:
        raise _ir_diagnostic(
            "invalid_ir",
            "checked IR must be UTF-8 bytes, JSON text, or a decoded JSON object.",
            details={"reader_code": "invalid_input_type", "actual": type(source).__name__},
        )
    if decode_failure is not None:
        raise decode_failure

    decoded: object = None
    read_failure: GenerateError | None = None
    try:
        read_structural_ir(raw_json)
        decoded = json.loads(raw_json)
    except StructuralIrError as error:
        read_failure = _classify_reader_error(error)
    except (ValueError, RecursionError):
        read_failure = _ir_diagnostic(
            "invalid_ir",
            "checked IR is not valid JSON.",
            details={"reader_code": "invalid_json"},
        )
    if read_failure is not None:
        raise read_failure
    if not isinstance(decoded, dict):
        raise _ir_diagnostic(
            "invalid_ir",
            "checked IR root must be a JSON object.",
            details={"reader_code": "invalid_document"},
        )
    document = cast(dict[str, object], decoded)
    canonical = b""
    canonical_failure: GenerateError | None = None
    try:
        canonical = canonical_structural_ir_bytes(document)
    except (IrNonCanonicalValue, TypeError, ValueError, RecursionError) as error:
        canonical_failure = _ir_diagnostic(
            "invalid_ir",
            "checked IR has no byte-exact canonical JSON form.",
            path=getattr(error, "path", ""),
            details={"reader_code": "non_canonical_ir"},
        )
    if canonical_failure is not None:
        raise canonical_failure
    return document, canonical


def _require_target(target: str) -> GenerateTarget:
    if not isinstance(cast(object, target), str) or target not in GENERATE_TARGETS:
        raise GenerateError(
            GenerateDiagnostic(
                code="unsupported_target",
                message="target must be one of the closed generate targets",
                path="target",
                stage="input",
                details={
                    "expected": sorted(GENERATE_TARGETS),
                    "actual": _option_actual_token(target),
                },
            )
        )
    return cast(GenerateTarget, target)


def _resolve_options(
    options: GenerateOptions | Mapping[str, object] | None,
) -> GenerateOptions:
    if options is None:
        return GenerateOptions()
    if isinstance(options, GenerateOptions):
        # Re-validate through the mapping path so post-construction mutation of a
        # frozen instance via object.__setattr__ cannot bypass option validation.
        return GenerateOptions.from_mapping(options.to_dict())
    if isinstance(cast(object, options), Mapping):
        return GenerateOptions.from_mapping(options)
    raise GenerateError(
        GenerateDiagnostic(
            code="invalid_option",
            message="options must be GenerateOptions, a mapping of options, or None",
            path="options",
            stage="options",
            details={
                "expected": "GenerateOptions | Mapping | None",
                "actual": type(options).__name__,
            },
        )
    )


_BACKEND_DEFINITION_SEGMENTS: Final[frozenset[str]] = frozenset({"objectTypes", "values"})
_BACKEND_NESTED_SEGMENTS: Final[frozenset[str]] = frozenset({"fields", "links", "type"})
_BACKEND_INDEX: Final[re.Pattern[str]] = re.compile(r"0|[1-9][0-9]*")


def _safe_backend_path(path: object) -> str | None:
    """Keep a backend path only when it is a canonical structural input pointer.

    Backend codec error paths start at a structural IR definition section and
    continue through fixed schema member tokens and canonical ASCII source-order
    array indices, never through IR `name` scalar values. Any other backend path
    is dropped at this public boundary.
    """
    if not isinstance(path, str) or not (path == "" or path.startswith("/")):
        return None
    if path == "":
        return ""
    segments = path[1:].split("/")
    if segments[0] not in _BACKEND_DEFINITION_SEGMENTS:
        return None
    if not _BACKEND_INDEX.fullmatch(segments[1] if len(segments) > 1 else ""):
        return None
    if all(
        _BACKEND_INDEX.fullmatch(segment) or segment in _BACKEND_NESTED_SEGMENTS
        for segment in segments[2:]
    ):
        return path
    return None


def _generation_error(target: GenerateTarget, error: Exception) -> GenerateError:
    details: dict[str, object] = {
        "backend": target,
        "backend_error_type": type(error).__name__,
    }
    path: str | None = None
    code = "generator_error"
    if isinstance(error, (StructuralIrError, IrNonCanonicalValue)):
        reader_code = getattr(error, "code", "non_canonical_ir")
        if not (isinstance(reader_code, str) and _BACKEND_CODE.fullmatch(reader_code)):
            reader_code = "non_canonical_ir"
        details["reader_code"] = reader_code
        code = f"reader_{reader_code}"
        candidate_path = getattr(error, "path", None)
        if isinstance(candidate_path, str):
            path = candidate_path
    else:
        backend_code = getattr(error, "code", None)
        if isinstance(backend_code, str) and _BACKEND_CODE.fullmatch(backend_code):
            code = backend_code
            details["backend_code"] = backend_code
        path = _safe_backend_path(getattr(error, "path", None))
    return GenerateError(
        GenerateDiagnostic(
            code="generation_failed",
            message=f"{target} package generation failed: {code}",
            path=path,
            stage="generation",
            source=f"{type(error).__module__}.{type(error).__name__}",
            details=details,
        )
    )


def _generate_files(
    target: GenerateTarget, canonical: bytes, options: GenerateOptions
) -> dict[str, bytes]:
    generated_bytes: Mapping[str, bytes] = {}
    generation_failure: GenerateError | None = None
    try:
        if target == "rust":
            generated = rust_codec_gen.generate_rust_codec_package(
                canonical.decode("utf-8"),
                ir_dependency_path=options.rust_ir_dependency_path,
            )
            generated_bytes = {name: text.encode("utf-8") for name, text in generated.items()}
        elif target == "typescript":
            generated = ts_codec_gen.generate_ts_codec_package(canonical)
            generated = {**generated, "package.json": '{"type": "module"}\n'}
            generated_bytes = {name: text.encode("utf-8") for name, text in generated.items()}
        else:
            generated_bytes = json_schema_gen.generate_json_schema_package(
                canonical, definition=options.definition
            )
    except Exception as error:
        generation_failure = _generation_error(target, error)
    if generation_failure is not None:
        raise generation_failure
    files = dict(generated_bytes)
    if options.include_source_ir:
        files["source-ir.json"] = canonical
    return dict(sorted(files.items()))


def generate_package(
    source: bytes | str | Mapping[str, object],
    *,
    target: str,
    options: GenerateOptions | Mapping[str, object] | None = None,
) -> GeneratedPackage:
    """Generate one complete domain package from checked structural IR `/2`.

    ``source`` is UTF-8 bytes, JSON text, or a decoded JSON object accepted by
    ``read_structural_ir``; canonical JCS bytes of that checked document define
    the source identity and digest shared by every backend. ``target`` is the
    closed literal ``"rust"``, ``"typescript"`` or ``"json-schema"``. Every failure raises
    :class:`GenerateError` with a structured :class:`GenerateDiagnostic` and no
    file set is returned.
    """
    checked_target = _require_target(target)
    checked_options = _resolve_options(options)
    document, canonical = _checked_source(source)
    digest = hashlib.sha256(canonical).hexdigest()
    ir_format = cast(str, document["irFormat"])
    descriptor_format = cast(str, document.get("descriptorFormat", "codology.ir.descriptor/1"))
    files = _generate_files(checked_target, canonical, checked_options)
    metadata = GenerationMetadata(
        api_version=GENERATE_API_VERSION,
        generator_version=GENERATE_API_VERSION,
        backend_versions=dict(_BACKEND_VERSIONS),
        target=checked_target,
        ir_format=ir_format,
        descriptor_format=descriptor_format,
        source_ir_identity=f"{ir_format}@sha256:{digest}",
        source_ir_sha256=digest,
        options=checked_options.to_dict(),
        options_fingerprint=checked_options.fingerprint(),
    )
    return GeneratedPackage(
        target=checked_target,
        files=MappingProxyType(files),
        metadata=metadata,
    )


_VALUE_FLAGS: Final = frozenset(
    {
        "--model",
        "--root",
        "--out",
        "--ir",
        "--target",
        "--option",
        "--manifest",
        "--payload",
        "--definition",
    }
)
_USAGE_FLAGS: Final = _VALUE_FLAGS | frozenset({"--json", "-h", "--help"})
_USAGE_COMMANDS: Final = frozenset(
    {"check", "export", "export-structural", "generate", "verify", "check-payload"}
)
_ABSOLUTE: Final = "absolute-path-string"
_UNKNOWN: Final = "redacted-argument"
_INVALID_ARGS: Final = "invalid command-line arguments"
_ARGUMENT_PREFIX: Final = re.compile(r"^argument ([A-Za-z0-9_/-]+): ")
_REQUIRED_PREFIX: Final = "the following arguments are required: "
_UNRECOGNIZED_PREFIX: Final = "unrecognized arguments: "
_IGNORED_EXPLICIT_PREFIX: Final = "ignored explicit argument "
_REPR_QUOTED: Final = re.compile(r"^(?:'((?:\\.|[^'\\])*)'|\"((?:\\.|[^\"\\])*)\")$")
_OWNED_ARGUMENT_LITERALS: Final = frozenset(_USAGE_FLAGS | {"command", "-h/--help"})


def _argv_element_is_path_like(element: str) -> bool:
    if contains_absolute_path_text(element):
        return True
    key, separator, value = element.partition("=")
    return bool(separator) and key.startswith("-") and starts_with_absolute_root(value)


def _owned_argument_literal(message: str) -> str | None:
    """Return an argparse action literal only when it is an owned flag/dest spelling."""
    match = _ARGUMENT_PREFIX.match(message)
    return match.group(1) if match and match.group(1) in _OWNED_ARGUMENT_LITERALS else None


def _owned_required_literals(message: str) -> list[str]:
    """Return only owned required-flag literals from argparse's required list."""
    _, separator, tail = message.partition(_REQUIRED_PREFIX)
    if not separator:
        return []
    return [token for token in tail.split(", ") if token in _OWNED_ARGUMENT_LITERALS]


def _ignored_explicit_token(message: str) -> str:
    """Classify a Python-repr quoted value structurally; never emit the caller value."""
    _, separator, tail = message.partition(_IGNORED_EXPLICIT_PREFIX)
    if not separator:
        return _UNKNOWN
    match = _REPR_QUOTED.fullmatch(tail.strip())
    if match is None:
        return _UNKNOWN
    value = ast.literal_eval(tail.strip())
    return _ABSOLUTE if isinstance(value, str) and _argv_element_is_path_like(value) else _UNKNOWN


def _tokenize_extras(extras: Sequence[str]) -> list[str]:
    """Emit exactly one fixed token per argparse extras element, preserving boundaries."""
    return [_ABSOLUTE if _argv_element_is_path_like(element) else _UNKNOWN for element in extras]


def synthesize_usage_message(message: str, *, extras: Sequence[str] | None = None) -> str:
    """Synthesize usage_error from argparse's structural templates and owned literals only."""
    literal = _owned_argument_literal(message)
    if message.startswith(_REQUIRED_PREFIX):
        return _REQUIRED_PREFIX + ", ".join(_owned_required_literals(message))
    if message.startswith(_UNRECOGNIZED_PREFIX):
        return (
            _UNRECOGNIZED_PREFIX + " ".join(_tokenize_extras(extras))
            if extras is not None
            else _INVALID_ARGS
        )
    if literal is not None and _IGNORED_EXPLICIT_PREFIX in message:
        return f"argument {literal}: {_IGNORED_EXPLICIT_PREFIX}'{_ignored_explicit_token(message)}'"
    if literal is not None and "expected one argument" in message:
        return f"argument {literal}: expected one argument"
    if "invalid choice:" in message:
        subject = literal if literal == "command" else "command"
        choices = ", ".join(repr(command) for command in sorted(_USAGE_COMMANDS))
        return f"argument {subject}: invalid choice: '{_UNKNOWN}' (choose from {choices})"
    if "root must be formatted" in message or "invalid _parse_root value" in message:
        return "argument --root: root must be formatted as identity@version"
    if message.startswith("ambiguous option:"):
        return f"ambiguous option: {_UNKNOWN}"
    blockers = ("not allowed with argument", "mutually exclusive", "one of the arguments")
    return (
        "invalid argument combination"
        if any(map(message.__contains__, blockers))
        else _INVALID_ARGS
    )


__all__ = [
    "GENERATE_API_VERSION",
    "GENERATE_ERROR_CODES",
    "GENERATE_STAGES",
    "GENERATE_TARGETS",
    "GenerateDiagnostic",
    "GenerateError",
    "GenerateOptions",
    "GenerateTarget",
    "GeneratedPackage",
    "GenerationMetadata",
    "generate_package",
    "synthesize_usage_message",
]
