"""Command-line entry point for static model checks, IR export and package generation."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any, ClassVar, NoReturn, TextIO, cast

from codology.author.compiler_api import (
    CompilerExportError,
    Diagnostic,
    check,
    export,
    export_structural_ir,
)
from codology.author.generate_api import (
    GENERATE_ERROR_CODES,
    GENERATE_TARGETS,
    GenerateDiagnostic,
    GenerateError,
    contains_absolute_path_text,
    generate_package,
    scrub_absolute_path_message,
    starts_with_absolute_root,
    synthesize_usage_message,
)
from codology.author.package_verify import (
    MANIFEST_NAME,
    PackageManifest,
    PackageVerifyError,
    build_manifest,
    check_protected_files,
    load_manifest,
    resolve_within_root,
    verify_package,
)
from codology.author.portable_check import check_portable_payload
from codology.declarations import Module
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey

_INVALID_INPUT_CODES = (GENERATE_ERROR_CODES - {"generation_failed"}) | {"invalid_arguments"}
_MANIFEST_SEGMENT = re.compile(r"^[A-Za-z0-9_.-][A-Za-z0-9_. -]*$")

_GENERATE_EPILOG = (
    "Exit codes: 0 success; 1 invalid input (target, options, IR or malformed --option); "
    "2 cannot-complete (generation, protected generated file, manifest or filesystem failure) "
    "or CLI usage. With --json, stdout carries only canonical JSON: GeneratedPackage on success, "
    "GenerateDiagnostic on failure. Without --json, human text goes to stdout (success) or "
    "stderr (failure). --manifest writes a relative generation manifest sidecar and protects "
    "recorded generated files from local edits on later regeneration."
)

_VERIFY_EPILOG = (
    "Exit codes: 0 fresh; 1 stale, modified, missing or unverified; "
    "2 cannot-complete (invalid input, manifest or read failure) or CLI usage. With --json, "
    "stdout carries only canonical JSON: PackageVerification on comparison, GenerateDiagnostic "
    "on failure. Hand-written files are reported but never overwritten."
)

_CHECK_PAYLOAD_EPILOG = (
    "Exit codes: 0 valid payload; 1 portable payload rejection; "
    "2 cannot-complete (invalid input, checked IR, definition selection or read failure) "
    "or CLI usage. With --json, stdout carries only canonical JSON: PortableCheckResult on "
    "comparison, GenerateDiagnostic on read failure. No generated schema is required."
)


def _empty_roots() -> list[DefinitionKey]:
    return []


def _empty_options() -> list[str]:
    return []


@dataclass
class _Arguments(argparse.Namespace):
    command: str = ""
    model: Path | None = None
    roots: list[DefinitionKey] = field(default_factory=_empty_roots)
    out: Path | None = None
    ir: Path | None = None
    target: str | None = None
    options: list[str] = field(default_factory=_empty_options)
    json_output: bool = False
    manifest: str | None = None
    payload: Path | None = None
    definition: str | None = None


def _normalized_output_segment(segment: str) -> str:
    """Comparison key for one path segment on Windows/NTFS filesystems."""
    return segment.rstrip(" .").casefold()


def _normalized_output_path(path: str | PurePosixPath) -> tuple[str, ...]:
    return tuple(_normalized_output_segment(part) for part in PurePosixPath(path).parts)


def _manifest_output_collision(
    manifest_name: str, files: Mapping[str, bytes], directory: Path | None = None
) -> GenerateDiagnostic | None:
    """Reject a sidecar path that aliases any generated file on the target filesystem."""
    collision = GenerateDiagnostic(
        code="invalid_arguments",
        message="manifest path conflicts with a generated package file",
        path="manifest",
        stage="input",
        details={"reason": "output_path_collision"},
    )
    key = _normalized_output_path(manifest_name)
    if any(_normalized_output_path(path) == key for path in files):
        return collision
    # Cover filesystem-level aliases (8.3 short names, links) when both paths exist.
    if directory is not None:
        sidecar = directory / manifest_name
        if sidecar.exists():
            for relative in files:
                target = directory / relative
                if target.exists():
                    with contextlib.suppress(OSError):
                        if os.path.samefile(sidecar, target):
                            return collision
    return None


def _manifest_containment_diagnostic(
    output_dir: Path, manifest_name: str
) -> GenerateDiagnostic | None:
    """Reject a manifest whose resolved path escapes the declared output root."""
    if resolve_within_root(output_dir, manifest_name) is not None:
        return None
    return GenerateDiagnostic(
        code="invalid_arguments",
        message="manifest path resolves outside the output directory",
        path="manifest",
        stage="input",
        details={"reason": "manifest_outside_output"},
    )


def _relative_manifest_name(value: str) -> tuple[str | None, GenerateDiagnostic | None]:
    """Accept only a safe relative POSIX sidecar path inside --out."""
    segments = value.split("/")
    if (
        not value
        or "\\" in value
        or contains_absolute_path_text(value)
        or value.startswith("/")
        or any(not _MANIFEST_SEGMENT.fullmatch(part) for part in segments)
        or any(_normalized_output_segment(part) in ("", ".", "..") for part in segments)
    ):
        return None, GenerateDiagnostic(
            code="invalid_arguments",
            message="manifest must be a relative POSIX path inside --out",
            path="manifest",
            stage="input",
        )
    return value, None


class _ProbeAbort(Exception):
    """Internal signal to abandon an owned-parser extras classification probe."""


def _unrecognized_extras(tokens: Sequence[str]) -> tuple[str, ...] | None:
    """Ask argparse's owned parser for element-preserving extras; never emit caller text."""
    parser = _parser()
    probes: list[argparse.ArgumentParser] = [parser]

    def abort(self: argparse.ArgumentParser, message: str) -> NoReturn:
        raise _ProbeAbort

    for action in parser._actions:
        choices: object = getattr(action, "choices", None)
        if isinstance(choices, dict):
            subparsers = cast("Mapping[str, argparse.ArgumentParser]", choices)
            probes.extend(subparsers.values())
    try:
        for probe in probes:
            probe.exit_on_error = False
            probe.error = abort  # type: ignore[method-assign]
        _, extras = parser.parse_known_args(list(tokens), namespace=_Arguments())
    except (argparse.ArgumentError, SystemExit, _ProbeAbort):
        return None
    return tuple(extras)


class _CliParser(argparse.ArgumentParser):
    machine_json: ClassVar[bool] = False

    def __init__(self, *args: Any, argv_tokens: Sequence[str] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.argv_tokens = tuple(argv_tokens)

    def error(self, message: str) -> NoReturn:
        extras = (
            _unrecognized_extras(self.argv_tokens)
            if message.startswith("unrecognized arguments: ")
            else None
        )
        safe_message = synthesize_usage_message(message, extras=extras)
        if _CliParser.machine_json:
            _write_machine(
                GenerateDiagnostic(
                    code="usage_error",
                    message=safe_message,
                    path="arguments",
                    stage="input",
                ).to_json()
            )
            self.exit(2)
        super().error(safe_message)


class _ModelLoadError(Exception):
    """A model file could not be imported or did not define an ownership group."""


def _parse_root(value: str) -> DefinitionKey:
    identity, separator, version = value.rpartition("@")
    if not separator or not identity or not version:
        raise argparse.ArgumentTypeError("root must be formatted as identity@version")
    return DefinitionKey(identity, version)


def _parser(argv_tokens: Sequence[str] = ()) -> argparse.ArgumentParser:
    parser = _CliParser(prog="codology", argv_tokens=argv_tokens)
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_CliParser)

    check_parser = commands.add_parser("check", help="validate a model")
    check_parser.add_argument("--model", type=Path, required=True, metavar="PATH")

    export_parser = commands.add_parser("export", help="export canonical IR")
    export_parser.add_argument("--model", type=Path, required=True, metavar="PATH")
    export_parser.add_argument(
        "--root",
        dest="roots",
        action="append",
        required=True,
        type=_parse_root,
        metavar="IDENTITY@VERSION",
    )
    export_parser.add_argument("--out", type=Path, metavar="PATH")

    structural_export_parser = commands.add_parser(
        "export-structural",
        help="export canonical structural IR v2",
    )
    structural_export_parser.add_argument("--model", type=Path, required=True, metavar="PATH")
    structural_export_parser.add_argument(
        "--root",
        dest="roots",
        action="append",
        required=True,
        type=_parse_root,
        metavar="IDENTITY@VERSION",
    )
    structural_export_parser.add_argument("--out", type=Path, metavar="PATH")

    generate_parser = commands.add_parser(
        "generate",
        help="generate a domain package from checked structural IR /2",
        description="Write the complete Rust or TypeScript package from the Python generate API.",
        epilog=_GENERATE_EPILOG,
    )
    generate_parser.add_argument("--ir", type=Path, required=True, metavar="PATH")
    generate_parser.add_argument(
        "--target",
        required=True,
        metavar="TARGET",
        help=f"package target: {', '.join(sorted(GENERATE_TARGETS))}",
    )
    generate_parser.add_argument("--out", type=Path, required=True, metavar="DIR")
    generate_parser.add_argument("--json", dest="json_output", action="store_true")
    generate_parser.add_argument(
        "--option",
        dest="options",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="typed GenerateOptions entry (JSON literal or plain string); repeatable",
    )
    generate_parser.add_argument(
        "--manifest",
        metavar="RELATIVE_PATH",
        help="write a generation manifest sidecar and protect its generated files",
    )

    verify_parser = commands.add_parser(
        "verify",
        help="verify workspace generated files against checked IR and its manifest",
        description="Distinguish fresh, stale, modified, missing and unverified packages.",
        epilog=_VERIFY_EPILOG,
    )
    verify_parser.add_argument("--ir", type=Path, required=True, metavar="PATH")
    verify_parser.add_argument(
        "--target",
        required=True,
        metavar="TARGET",
        help=f"package target: {', '.join(sorted(GENERATE_TARGETS))}",
    )
    verify_parser.add_argument("--out", type=Path, required=True, metavar="DIR")
    verify_parser.add_argument("--json", dest="json_output", action="store_true")
    verify_parser.add_argument(
        "--option",
        dest="options",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="typed GenerateOptions entry (JSON literal or plain string); repeatable",
    )
    verify_parser.add_argument(
        "--manifest",
        metavar="RELATIVE_PATH",
        help=f"manifest sidecar relative to --out (default: {MANIFEST_NAME})",
    )

    check_payload_parser = commands.add_parser(
        "check-payload",
        help="check a wire payload against one exact definition in checked structural IR",
        description="Apply the complete portable payload contract from checked IR.",
        epilog=_CHECK_PAYLOAD_EPILOG,
    )
    check_payload_parser.add_argument("--ir", type=Path, required=True, metavar="PATH")
    check_payload_parser.add_argument("--payload", type=Path, required=True, metavar="PATH")
    check_payload_parser.add_argument(
        "--definition",
        metavar="IDENTITY@VERSION",
        help="exact payload definition; required when the IR has more than one instance definition",
    )
    check_payload_parser.add_argument("--json", dest="json_output", action="store_true")
    return parser


def _write_machine(payload: bytes) -> None:
    sys.stdout.buffer.write(payload + b"\n")
    sys.stdout.buffer.flush()


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.name


def _finish_failure(diagnostic: GenerateDiagnostic, json_mode: bool) -> int:
    if json_mode:
        _write_machine(diagnostic.to_json())
    else:
        print(f"codology: {GenerateError(diagnostic)}", file=sys.stderr)
    return 1 if diagnostic.code in _INVALID_INPUT_CODES else 2


def _parse_cli_options(
    items: Sequence[str],
) -> tuple[dict[str, object], GenerateDiagnostic | None]:
    mapping: dict[str, object] = {}
    for item in items:
        name, separator, raw = item.partition("=")
        if not separator or not name:
            return {}, GenerateDiagnostic(
                code="invalid_arguments",
                message="option must be formatted as NAME=VALUE",
                path="options",
                stage="input",
            )
        try:
            mapping[name] = json.loads(raw)
        except (ValueError, RecursionError):
            mapping[name] = raw
    return mapping, None


def _ensure_dir(directory: Path, created: list[Path]) -> None:
    missing: list[Path] = []
    cursor = directory
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    for item in reversed(missing):
        item.mkdir()
        created.append(item)


def _write_package(
    output_dir: Path,
    files: Mapping[str, bytes],
    sidecar: tuple[Path, bytes] | None = None,
) -> None:
    """Stage the complete package, then commit with backup/rollback on any I/O failure."""
    entries = [(output_dir / relative, content) for relative, content in files.items()]
    if sidecar is not None:
        entries.append(sidecar)
    for target, _content in entries:
        if resolve_within_root(output_dir, target.relative_to(output_dir)) is None:
            raise OSError("output path resolves outside the output directory")
    created_dirs: list[Path] = []
    try:
        _ensure_dir(output_dir.parent, created_dirs)
        with tempfile.TemporaryDirectory(
            prefix=".codology-generate-", dir=output_dir.parent
        ) as temp_name:
            temp = Path(temp_name)
            stage = temp / "package"
            backups = temp / "backup"
            stage.mkdir()
            backups.mkdir()

            prepared: list[tuple[Path, Path, Path | None]] = []
            for index, (target, content) in enumerate(entries):
                staged = stage / str(index)
                staged.write_bytes(content)
                backup: Path | None = None
                if target.is_symlink() or target.exists():
                    if target.is_symlink() or not target.is_file():
                        raise OSError(f"output path is not a regular file: {target.name}")
                    backup = backups / str(index)
                    shutil.copy2(target, backup)
                prepared.append((target, staged, backup))

            committed: list[tuple[Path, Path | None]] = []
            try:
                for target, staged, backup in prepared:
                    _ensure_dir(target.parent, created_dirs)
                    os.replace(staged, target)
                    committed.append((target, backup))
            except OSError:
                for target, backup in reversed(committed):
                    if backup is not None:
                        os.replace(backup, target)
                    else:
                        target.unlink(missing_ok=True)
                raise
    except OSError:
        for directory in reversed(created_dirs):
            with contextlib.suppress(OSError):
                directory.rmdir()
        raise


def _load_recorded_manifest(
    output_dir: Path, manifest_name: str | None
) -> tuple[PackageManifest | None, GenerateDiagnostic | None]:
    if manifest_name is None:
        return None, None
    manifest_path = output_dir / manifest_name
    if not (manifest_path.is_file() or manifest_path.is_symlink()):
        return None, None
    try:
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise OSError("not a regular file")
        return load_manifest(manifest_path), None
    except PackageVerifyError as error:
        return None, error.diagnostic
    except OSError:
        return None, GenerateDiagnostic(
            code="invalid_manifest",
            message="generation manifest is not a regular file",
            path=MANIFEST_NAME,
            stage="generation",
            details={"reason": "not_regular_file"},
        )


def _read_generate_inputs(
    arguments: _Arguments,
) -> tuple[bytes | None, dict[str, object] | None, GenerateDiagnostic | None]:
    if arguments.ir is None or arguments.target is None or arguments.out is None:
        raise AssertionError("argparse accepted generate/verify without --ir/--target/--out")
    try:
        raw_ir = arguments.ir.read_bytes()
    except OSError as error:
        return (
            None,
            None,
            GenerateDiagnostic(
                code="input_read_failed",
                message=f"could not read IR file: {error.strerror or type(error).__name__}",
                path=_display_path(arguments.ir),
                stage="input",
            ),
        )
    options, parse_error = _parse_cli_options(arguments.options)
    return raw_ir, options, parse_error


def _run_generate(arguments: _Arguments, json_mode: bool) -> int:
    raw_ir, options, input_error = _read_generate_inputs(arguments)
    if input_error is not None:
        return _finish_failure(input_error, json_mode)
    assert raw_ir is not None and arguments.target is not None and arguments.out is not None

    manifest_name: str | None = None
    if arguments.manifest is not None:
        manifest_name, manifest_error = _relative_manifest_name(arguments.manifest)
        if manifest_error is not None:
            return _finish_failure(manifest_error, json_mode)
    elif (arguments.out / MANIFEST_NAME).is_file():
        manifest_name = MANIFEST_NAME

    try:
        package = generate_package(raw_ir, target=arguments.target, options=options)
    except GenerateError as error:
        return _finish_failure(error.diagnostic, json_mode)

    if manifest_name is not None:
        contained = _manifest_containment_diagnostic(arguments.out, manifest_name)
        if contained is not None:
            return _finish_failure(contained, json_mode)
        collision = _manifest_output_collision(manifest_name, package.files, arguments.out)
        if collision is not None:
            return _finish_failure(collision, json_mode)

    recorded, manifest_error = _load_recorded_manifest(arguments.out, manifest_name)
    if manifest_error is not None:
        return _finish_failure(manifest_error, json_mode)
    try:
        check_protected_files(arguments.out, package, recorded)
    except (PackageVerifyError, OSError) as error:
        diagnostic = (
            error.diagnostic
            if isinstance(error, PackageVerifyError)
            else GenerateDiagnostic(
                code="generated_file_modified",
                message="could not read recorded generated file",
                path=MANIFEST_NAME,
                stage="generation",
                details={"reason": type(error).__name__},
            )
        )
        return _finish_failure(diagnostic, json_mode)

    # An auto-discovered default manifest is refreshed on success so generate
    # and verify always discover the same provenance record.
    sidecar: tuple[Path, bytes] | None = None
    if manifest_name is not None:
        sidecar = (arguments.out / manifest_name, build_manifest(package).to_json())
    try:
        _write_package(arguments.out, package.files, sidecar)
    except OSError as error:
        return _finish_failure(
            GenerateDiagnostic(
                code="output_write_failed",
                message=(
                    f"could not write generated package: {error.strerror or type(error).__name__}"
                ),
                path=_display_path(arguments.out),
                stage="generation",
            ),
            json_mode,
        )

    if json_mode:
        _write_machine(package.to_json())
    else:
        print(
            f"generated {package.target} package: {len(package.files)} files, "
            f"digest {package.digest} -> {_display_path(arguments.out)}"
        )
    return 0


def _run_verify(arguments: _Arguments, json_mode: bool) -> int:
    raw_ir, options, input_error = _read_generate_inputs(arguments)
    if input_error is not None:
        return _finish_failure(input_error, json_mode)
    assert raw_ir is not None and arguments.target is not None and arguments.out is not None

    manifest_name = MANIFEST_NAME
    if arguments.manifest is not None:
        manifest_name, manifest_error = _relative_manifest_name(arguments.manifest)
        if manifest_error is not None:
            return _finish_failure(manifest_error, json_mode)
    assert manifest_name is not None
    contained = _manifest_containment_diagnostic(arguments.out, manifest_name)
    if contained is not None:
        return _finish_failure(contained, json_mode)

    try:
        package = generate_package(raw_ir, target=arguments.target, options=options)
        collision = _manifest_output_collision(manifest_name, package.files, arguments.out)
        if collision is not None:
            return _finish_failure(collision, json_mode)
        recorded, manifest_error = _load_recorded_manifest(arguments.out, manifest_name)
        if manifest_error is not None:
            return _finish_failure(manifest_error, json_mode)
        verification = verify_package(package, arguments.out, recorded, manifest_name=manifest_name)
    except GenerateError as error:
        return _finish_failure(error.diagnostic, json_mode)
    except OSError as error:
        return _finish_failure(
            GenerateDiagnostic(
                code="output_read_failed",
                message=f"could not read workspace: {error.strerror or type(error).__name__}",
                path=_display_path(arguments.out),
                stage="generation",
            ),
            json_mode,
        )

    if json_mode:
        _write_machine(verification.to_json())
    elif verification.status == "fresh":
        print(
            f"fresh {package.target} package: {verification.file_count} files, "
            f"digest {verification.expected_digest}"
        )
    else:
        details = [f"stale={str(verification.stale).lower()}"]
        if verification.modified_paths:
            details.append(f"modified={','.join(verification.modified_paths)}")
        if verification.missing_paths:
            details.append(f"missing={','.join(verification.missing_paths)}")
        print(
            f"codology: {verification.status} {package.target} package ({' '.join(details)})",
            file=sys.stderr,
        )
    return 0 if verification.status == "fresh" else 1


def _run_check_payload(arguments: _Arguments, json_mode: bool) -> int:
    if arguments.ir is None or arguments.payload is None:
        raise AssertionError("argparse accepted check-payload without --ir/--payload")
    inputs: list[tuple[str, Path]] = [("IR", arguments.ir), ("payload", arguments.payload)]
    raw: dict[str, bytes] = {}
    for label, path in inputs:
        try:
            raw[label] = path.read_bytes()
        except OSError as error:
            return _finish_failure(
                GenerateDiagnostic(
                    code="input_read_failed",
                    message=(
                        f"could not read {label} file: {error.strerror or type(error).__name__}"
                    ),
                    path=_display_path(path),
                    stage="input",
                ),
                json_mode,
            )
    result = check_portable_payload(raw["IR"], raw["payload"], definition=arguments.definition)
    if json_mode:
        _write_machine(result.to_json())
    elif result.ok:
        assert result.diagnostic is None
        print(f"valid {result.definition['identity']}@{result.definition['version']} payload")
    else:
        assert result.diagnostic is not None
        print(
            f"codology: {result.diagnostic.code} at {result.diagnostic.path!r}",
            file=sys.stderr,
        )
    return result.exit_code


def _model_display_name(path: Path) -> str:
    text = str(path)
    if starts_with_absolute_root(text) or contains_absolute_path_text(text):
        return "absolute-path-string"
    return "model-file"


def _load_model(path: Path) -> tuple[ModuleDeclarations, ...]:
    display = _model_display_name(path)
    if not path.is_file():
        raise _ModelLoadError(f"model file does not exist: {display}")

    module_name = f"_codology_model_{uuid.uuid4().hex}"
    model: ModuleType | None = None
    load_failure: _ModelLoadError | None = None
    try:
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise _ModelLoadError(f"cannot load model file: {display}")
        model = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = model
        spec.loader.exec_module(model)
    except _ModelLoadError as error:
        sys.modules.pop(module_name, None)
        load_failure = error
    except Exception as error:
        sys.modules.pop(module_name, None)
        message = scrub_absolute_path_message(
            f"could not import model {display}: {type(error).__name__}"
        )
        load_failure = _ModelLoadError(message)
    if load_failure is not None:
        raise load_failure
    assert model is not None

    groups = tuple(value for value in vars(model).values() if isinstance(value, ModuleDeclarations))
    if groups:
        return groups

    module_classes: list[type[Module]] = []
    for value in vars(model).values():
        if (
            isinstance(value, type)
            and value is not Module
            and issubclass(value, Module)
            and value.__module__ == model.__name__
        ):
            module_classes.append(value)
    if not module_classes:
        raise _ModelLoadError(f"model file has no Module declaration: {display}")
    return tuple(
        ModuleDeclarations(module_class, module_class.exports) for module_class in module_classes
    )


def _format_diagnostic(group: str, message: str, location: str | None) -> str:
    text = f"{group}: {message}"
    return f"{text} ({location})" if location is not None else text


def _print_diagnostics(diagnostics: Sequence[Diagnostic], stream: TextIO) -> None:
    for diagnostic in diagnostics:
        print(
            _format_diagnostic(diagnostic.group, diagnostic.message, diagnostic.location),
            file=stream,
        )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return its slice-level process exit code."""
    tokens = tuple(argv) if argv is not None else tuple(sys.argv[1:])
    _CliParser.machine_json = "--json" in tokens and (
        "generate" in tokens or "verify" in tokens or "check-payload" in tokens
    )
    try:
        arguments = _parser(argv_tokens=tokens).parse_args(list(tokens), namespace=_Arguments())
        if arguments.command == "generate":
            return _run_generate(arguments, arguments.json_output)
        if arguments.command == "verify":
            return _run_verify(arguments, arguments.json_output)
        if arguments.command == "check-payload":
            return _run_check_payload(arguments, arguments.json_output)
        if arguments.model is None:
            raise AssertionError("argparse accepted a command without --model")
        try:
            modules = _load_model(arguments.model)
        except _ModelLoadError as error:
            print(f"codology: {error}", file=sys.stderr)
            return 2

        if arguments.command == "check":
            report = check(modules)
            if not report.ok:
                _print_diagnostics(report.diagnostics, sys.stdout)
                return 1
            print("ok")
            return 0

        if arguments.command in ("export", "export-structural"):
            try:
                payload = (
                    export_structural_ir(modules, arguments.roots)
                    if arguments.command == "export-structural"
                    else export(modules, arguments.roots)
                )
            except CompilerExportError as error:
                _print_diagnostics(error.diagnostics, sys.stderr)
                return 1
            try:
                if arguments.out is None:
                    sys.stdout.buffer.write(payload)
                else:
                    arguments.out.write_bytes(payload)
            except OSError as error:
                detail = scrub_absolute_path_message(
                    f"could not write output: {error.strerror or type(error).__name__}"
                )
                print(f"codology: {detail}", file=sys.stderr)
                return 2
            return 0

        raise AssertionError(f"unexpected command: {arguments.command}")
    finally:
        _CliParser.machine_json = False


if __name__ == "__main__":
    raise SystemExit(main())
