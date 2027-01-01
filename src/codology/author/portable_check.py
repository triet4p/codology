# pyright: reportPrivateUsage=false
"""Portable payload checker driven by checked structural IR, never by a schema.

The exact requested ``(identity, version)`` definition is resolved from a
validated ``codology.ir.minimal/2`` document; the payload is then judged by the
same S69 portable codec used by the Python/Rust/TypeScript readers, followed by
canonical encode to enforce output-order and round-trip guarantees. Diagnostics
carry a stable code, JSON Pointer path, expected domain and value-free actual
type without echoing untrusted payload content.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal, cast

from codology.author.generate_api import (
    GenerateDiagnostic,
    GenerateError,
    _checked_source,
)
from codology.model._behavior_ir_parser import read_behavior_ir
from codology.model._structural_ir_codec import decode_payload, encode_payload
from codology.model._structural_ir_codec_json import _canonical_bytes
from codology.model._structural_ir_codec_types import (
    ScalarKeyShape,
    codec_definition_from_structural,
)
from codology.model._structural_ir_types import (
    StructuralDefinition,
    StructuralIrDocument,
    StructuralIrError,
    StructuralKey,
)
from codology.model.structural_ir import read_structural_ir

CHECK_API_VERSION: Final = "0.1.0"
CHECK_STAGES: Final[frozenset[str]] = frozenset({"input", "ir", "definition", "payload"})

type CheckStatus = Literal[
    "valid", "payload_invalid", "invalid_input", "invalid_ir", "invalid_definition"
]

_CODE: Final = re.compile(r"^[a-z][a-z0-9_]*$")
_SAFE_TEXT: Final = re.compile(r"^[A-Za-z0-9 .,:/<>_\-{}\[\]±]{1,128}$")
_PATH_SEGMENT: Final = re.compile(r"^[A-Za-z0-9_.~-]+$")
_SAFE_ACTUALS: Final = frozenset(
    {
        "missing",
        "null",
        "UNDEFINED",
        "mismatch",
        "empty input",
        "trailing content",
        "end of input",
        "too many digits",
        "money value",
        "invalid_json",
        "str",
        "int",
        "float",
        "bool",
        "dict",
        "list",
        "tuple",
        "bytes",
        "NoneType",
        "object",
        "array",
        "string",
        "boolean",
        "number",
        "integer",
    }
)
_BEHAVIOR_PREFIX: Final = "org.codology.behavior/"
_INSTANCE_KINDS: Final = ("ObjectType", "Value", "Interface")
_SOURCE_CODEC: Final = "codology.model._structural_ir_codec"
_IR_INDEX: Final = re.compile(r"0|[1-9][0-9]*")
_CANONICAL_IR_SEGMENTS: Final = frozenset(
    {
        "irFormat",
        "descriptorFormat",
        "modules",
        "objectTypes",
        "values",
        "interfaces",
        "compositions",
        "extensions",
        "definition",
        "wireFormat",
        "org.codology.behavior~11",
        "org.codology.behavior~12",
        "actions",
        "approval",
        "behaviorExports",
        "calls",
        "cardinality",
        "commitRequirement",
        "constraints",
        "contract",
        "currency",
        "dedupKey",
        "dependency",
        "effects",
        "exports",
        "fields",
        "format",
        "functions",
        "identity",
        "implements",
        "key",
        "keyType",
        "kind",
        "left",
        "links",
        "maxExclusive",
        "maxInclusive",
        "members",
        "minExclusive",
        "minInclusive",
        "minor_unit_scale",
        "name",
        "navigable",
        "nullable",
        "open",
        "op",
        "operand",
        "operator",
        "owner",
        "parameter",
        "params",
        "parts",
        "path",
        "payload",
        "permission",
        "precision",
        "scale",
        "reads",
        "required",
        "result",
        "right",
        "role",
        "selfApproval",
        "target",
        "type",
        "unit",
        "value",
        "version",
        "visibility",
        "when",
        "writes",
    }
)


def _empty_details() -> dict[str, object]:
    return {}


def _empty_definition() -> dict[str, str]:
    return {}


def _safe_code(raw: object) -> str:
    return raw if isinstance(raw, str) and _CODE.fullmatch(raw) else "portable_check_failed"


def _safe_path(raw: object) -> str:
    """Payload-stage pointer: keep oracle-contractual member names, drop unsafe text."""
    if not isinstance(raw, str) or not raw:
        return ""
    if not raw.startswith("/"):
        return ""
    parts = raw[1:].split("/")
    return "/" + "/".join(
        part if _PATH_SEGMENT.fullmatch(part) else "redacted-member" for part in parts
    )


def _safe_ir_path(raw: object) -> str:
    """IR/definition-stage pointer: only canonical IR grammar segments survive."""
    if not isinstance(raw, str) or not raw.startswith("/"):
        return ""
    parts = raw[1:].split("/")
    return "/" + "/".join(
        part if part in _CANONICAL_IR_SEGMENTS or _IR_INDEX.fullmatch(part) else "redacted-member"
        for part in parts
    )


def _safe_token(raw: object) -> str:
    if raw is None:
        return "unspecified"
    if isinstance(raw, str):
        return raw if _SAFE_TEXT.fullmatch(raw) else "str"
    if isinstance(raw, (tuple, list, set, frozenset)):
        return "declared member"
    return type(raw).__name__


def _safe_actual_token(raw: object) -> str:
    """Never emit caller text in the actual field; only types or fixed sentinels."""
    if raw is None:
        return "NoneType"
    if isinstance(raw, str) and raw in _SAFE_ACTUALS:
        return raw
    return type(raw).__name__


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode("ascii")


@dataclass(frozen=True, slots=True)
class PortableDiagnostic:
    """One value-free structured failure from the portable check operation."""

    code: str
    message: str
    path: str
    expected: str
    actual: str
    stage: str
    source: str | None = None
    details: Mapping[str, object] = field(default_factory=_empty_details)

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "expected": self.expected,
            "actual": self.actual,
            "stage": self.stage,
            "source": self.source,
            "details": dict(self.details),
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


@dataclass(frozen=True, slots=True)
class PortableCheckResult:
    """Machine-readable verdict for one exact IR definition and wire payload."""

    ok: bool
    status: CheckStatus
    exit_code: int
    definition: Mapping[str, str] = field(default_factory=_empty_definition)
    diagnostic: PortableDiagnostic | None = None
    canonical: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "status": self.status,
            "exit_code": self.exit_code,
            "definition": dict(self.definition),
            "diagnostic": None if self.diagnostic is None else self.diagnostic.to_dict(),
            "canonical": self.canonical,
        }

    def to_json(self) -> bytes:
        return _canonical_json(self.to_dict())


def _failure(
    status: Literal["payload_invalid", "invalid_input", "invalid_ir", "invalid_definition"],
    diagnostic: PortableDiagnostic,
    definition: Mapping[str, str] | None = None,
) -> PortableCheckResult:
    return PortableCheckResult(
        ok=False,
        status=status,
        exit_code=1 if status == "payload_invalid" else 2,
        definition={} if definition is None else dict(definition),
        diagnostic=diagnostic,
    )


def _ir_diagnostic(error: GenerateDiagnostic) -> PortableDiagnostic:
    details = error.details
    return PortableDiagnostic(
        code=_safe_code(error.code),
        message="checked IR rejected before payload evaluation",
        path=_safe_ir_path(error.path or ""),
        expected=_safe_token(details.get("expected")),
        actual=_safe_token(details.get("actual")),
        stage="ir",
        source=error.source,
        details={"reader_code": _safe_code(details.get("reader_code"))},
    )


def _reader_diagnostic(error: StructuralIrError, stage: str) -> PortableDiagnostic:
    path = _safe_ir_path(error.path) if stage in ("ir", "definition") else _safe_path(error.path)
    return PortableDiagnostic(
        code=_safe_code(error.code),
        message="portable descriptor or payload rejected by the exact codec",
        path=path,
        expected=_safe_token(error.expected),
        actual=_safe_actual_token(error.actual),
        stage=stage,
        source=_SOURCE_CODEC,
    )


def _definition_diagnostic(
    code: str, message: str, path: str, expected: str, actual: object = "missing"
) -> PortableDiagnostic:
    return PortableDiagnostic(
        code=code,
        message=message,
        path=path,
        expected=expected,
        actual=_safe_actual_token(actual),
        stage="definition",
    )


def _instance_definitions(document: StructuralIrDocument) -> list[StructuralDefinition]:
    return [*document.object_types, *document.values, *document.interfaces]


def _select_definition(
    document: StructuralIrDocument, definition: str | None
) -> tuple[StructuralDefinition | None, PortableDiagnostic | None]:
    if definition is None:
        candidates = _instance_definitions(document)
        if len(candidates) != 1:
            return None, _definition_diagnostic(
                "ambiguous_definition",
                "checked IR does not identify one payload definition; select an exact definition",
                "/definition",
                "single instance definition or exact identity@version",
                "multiple" if candidates else "none",
            )
        return candidates[0], None
    identity, separator, version = definition.rpartition("@")
    if not separator or not identity.strip() or not version.strip():
        return None, _definition_diagnostic(
            "invalid_definition",
            "definition must be formatted as identity@version",
            "/definition",
            "identity@version",
            definition,
        )
    selected = document.lookup(identity, version)
    if selected is None:
        return None, _definition_diagnostic(
            "missing_definition",
            "selected definition is absent from the checked IR",
            "/definition",
            "exact identity@version in checked IR",
        )
    if selected.kind not in _INSTANCE_KINDS:
        return None, _definition_diagnostic(
            "unsupported_definition_kind",
            "selected definition has no instance payload fields",
            "/definition",
            "ObjectType, Value or Interface",
            selected.kind,
        )
    return selected, None


def _key_shapes(document: StructuralIrDocument) -> Mapping[StructuralKey, ScalarKeyShape]:
    """Derive target key shapes exactly as the S69 Rust/TypeScript codecs do."""
    return {
        StructuralKey(item.identity, item.version): ScalarKeyShape("str")
        for item in document.object_types
        if item.key_type is not None
    }


def _ir_document(raw_ir: bytes | str | Mapping[str, object]) -> tuple[StructuralIrDocument, str]:
    _, canonical = _checked_source(raw_ir)
    text = canonical.decode("utf-8")
    root = cast(dict[str, object], json.loads(text))
    extensions = root.get("extensions")
    if isinstance(extensions, dict):
        names = cast(dict[str, object], extensions)
        if any(key.startswith(_BEHAVIOR_PREFIX) for key in names):
            read_behavior_ir(text)
    return read_structural_ir(text), text


def check_portable_payload(
    ir_source: bytes | str | Mapping[str, object],
    payload_source: bytes | str | Mapping[str, object],
    *,
    definition: str | None = None,
) -> PortableCheckResult:
    """Check one wire payload against all portable constraints of one exact IR definition.

    ``ir_source`` is UTF-8 bytes, JSON text or a decoded JSON object accepted by
    the strict structural IR reader; ``payload_source`` is raw JSON text/bytes
    (required to detect duplicate object members) or an already-decoded JSON
    value. ``definition`` selects ``identity@version``; when omitted, the IR
    must contain exactly one instance definition. No schema file is read.
    """
    try:
        document, _text = _ir_document(ir_source)
    except GenerateError as error:
        return _failure("invalid_ir", _ir_diagnostic(error.diagnostic))
    except StructuralIrError as error:
        return _failure("invalid_ir", _reader_diagnostic(error, "ir"))
    except (UnicodeDecodeError, ValueError, RecursionError, TypeError):
        return _failure(
            "invalid_ir",
            PortableDiagnostic(
                code="invalid_ir",
                message="checked IR rejected before payload evaluation",
                path="",
                expected="checked IR document",
                actual="invalid_json",
                stage="ir",
            ),
        )

    selected, selection_error = _select_definition(document, definition)
    if selection_error is not None:
        return _failure("invalid_definition", selection_error)
    assert selected is not None
    label = {"identity": selected.identity, "version": selected.version}
    shapes = _key_shapes(document)
    try:
        codec_definition = codec_definition_from_structural(selected, document, key_shapes=shapes)
    except StructuralIrError as error:
        return _failure("invalid_definition", _reader_diagnostic(error, "definition"), label)
    try:
        native = decode_payload(payload_source, codec_definition, document, key_shapes=shapes)
        wire = encode_payload(native, codec_definition, document, key_shapes=shapes)
        canonical = _canonical_bytes(wire).decode("utf-8")
    except StructuralIrError as error:
        return _failure("payload_invalid", _reader_diagnostic(error, "payload"), label)
    except (UnicodeDecodeError, ValueError, RecursionError, TypeError):
        return _failure(
            "payload_invalid",
            PortableDiagnostic(
                code="invalid_json",
                message="payload has no exact portable JSON form",
                path="",
                expected="single JSON value",
                actual="invalid_json",
                stage="payload",
                source=_SOURCE_CODEC,
            ),
            label,
        )
    return PortableCheckResult(
        ok=True,
        status="valid",
        exit_code=0,
        definition=label,
        diagnostic=None,
        canonical=canonical,
    )


__all__ = [
    "CHECK_API_VERSION",
    "CHECK_STAGES",
    "PortableCheckResult",
    "PortableDiagnostic",
    "check_portable_payload",
]
