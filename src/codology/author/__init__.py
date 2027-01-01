"""Author-facing static descriptions, checks, generation and diagnostics."""

from codology.author.generate_api import (
    GENERATE_API_VERSION,
    GENERATE_ERROR_CODES,
    GENERATE_STAGES,
    GENERATE_TARGETS,
    GenerateDiagnostic,
    GeneratedPackage,
    GenerateError,
    GenerateOptions,
    GenerateTarget,
    GenerationMetadata,
    generate_package,
)
from codology.author.portable_check import (
    CHECK_API_VERSION,
    CHECK_STAGES,
    PortableCheckResult,
    PortableDiagnostic,
    check_portable_payload,
)

__all__ = [
    "CHECK_API_VERSION",
    "CHECK_STAGES",
    "PortableCheckResult",
    "PortableDiagnostic",
    "check_portable_payload",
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
]
